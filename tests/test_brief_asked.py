"""Questions that name no item by key, and briefs trimmed to the relation asked, on the hand-made tracker of
``test_brief_parts`` with a runbook, a second project, a decision that replaces another and one more
RELATES_TO link: whole briefs written out line by line.

The tracker leaves LDR-13 and its reporter out of the region, so the words of a hidden item's title are
checked against the fence too: they name nothing, and the brief falls to the search guess it gave before.
"""

from __future__ import annotations

from collections.abc import Sequence

from edgewise.brief import GUESSED_LINE, MAX_CHAINS, Brief, Briefer, Lexicon
from edgewise.connect import RegionGraph
from tests.test_brief_parts import ENDS, HIDDEN, LABELS, LINKS, TITLES, TYPES

RUNBOOK = "Doc:docs/exports/audit-log-runbook.md"
MORE_TYPES = (*TYPES, "REFERENCES", "SUPERSEDES")
MORE_ENDS = {
    **ENDS,
    "REFERENCES": (frozenset({"Doc"}), frozenset({"Ticket"})),
    "SUPERSEDES": (frozenset({"Decision"}), frozenset({"Decision"})),
}
MORE_LINKS = [
    *LINKS,
    (RUNBOOK, "AUTHORED_BY", "Person:kit"),
    (RUNBOOK, "REFERENCES", "Ticket:QRY-112"),
    ("Ticket:TLY-7", "IN_PROJECT", "Project:TLY"),
    ("Ticket:QRY-9", "RELATES_TO", "Ticket:QRY-49"),
    ("Decision:D-301", "SUPERSEDES", "Decision:D-273"),
    ("Decision:D-301", "DECIDED_BY", "Person:juno"),
]
MORE_TITLES = {
    **TITLES,
    RUNBOOK: "Audit log export runbook",
    "Project:TLY": "Billing",
    "Decision:D-301": "Saved views keep their own sort",
}


def ask(question: str, *, leave_out: Sequence[str] = HIDDEN) -> Brief:
    members = [i for i in MORE_TITLES if i not in leave_out]
    links = [x for x in MORE_LINKS if x[0] in members and x[2] in members]
    g = RegionGraph.build(members, lambda i: i.partition(":")[0], links, lambda *_: True)
    lex = Lexicon.build({i: t for i, t in MORE_TITLES.items() if i in members})
    b = Briefer(
        graph=g, lex=lex, schema_types=MORE_TYPES, allowed_types=MORE_TYPES, labels=LABELS, ends=MORE_ENDS
    )
    return b.brief(question, fields=lambda ids: {}, search=lambda q: "Commit:5c28098788")


def lines(question: str, *, leave_out: Sequence[str] = HIDDEN) -> list[str]:
    return ask(question, leave_out=leave_out).text.splitlines()


# A project by its name, a person by their handle, a doc by its title's words -----------------------------


def test_a_project_named_before_its_label_is_walked_the_asked_way() -> None:
    b = ask("What is blocking the Exports project?")
    assert b.anchors == (("Project:QRY", "title"),)
    assert b.text.splitlines() == [
        "QRY (Project: Exports and reports)"
        " <-IN_PROJECT- QRY-49 (Ticket: Report filter loses the column order)"
        " <-BLOCKS- QRY-112 (Ticket: Audit log export ignores the date filter)",
        "QRY <-IN_PROJECT- QRY-49 <-BLOCKS- TLY-7 (Ticket: Payment retry is late by a day)",
    ]


def test_a_project_named_before_its_label_the_other_way() -> None:
    assert lines("Which tickets is the Billing project blocked by?") == [
        "TLY (Project: Billing) <-IN_PROJECT- TLY-7 (Ticket: Payment retry is late by a day)"
        " <-BLOCKS- TLY-208 (Ticket: Tax line shows stale data)",
    ]


def test_a_person_named_by_handle_gets_the_relation_the_verb_names() -> None:
    b = ask("What is juno working on?")
    assert b.anchors == (("Person:juno", "key"),)
    assert b.text.splitlines() == [
        "juno (Person: Juno Hale)"
        " <-ASSIGNED_TO- QRY-4 (Ticket: Shared report link fails for names with commas)",
        "juno <-ASSIGNED_TO- QRY-10 (Ticket: Export email is late)",
        "juno <-ASSIGNED_TO- QRY-16 (Ticket: Scheduled report sends twice)",
        "juno <-ASSIGNED_TO- QRY-49 (Ticket: Report filter loses the column order)",
        "juno <-ASSIGNED_TO- TLY-13 (Ticket: Invoice total rounds the wrong way)",
    ]


def test_a_doc_named_by_its_title_words_and_label() -> None:
    b = ask("Who wrote the audit log export runbook?")
    assert b.anchors == ((RUNBOOK, "title"),)
    assert b.text == (
        "docs/exports/audit-log-runbook.md (Doc: Audit log export runbook)"
        " -AUTHORED_BY-> kit (Person: Kit Marsh)"
    )


# Words of some titles ----------------------------------------------------------------------------------


def test_title_words_with_a_named_link_say_how_they_were_read_and_lead_with_the_asked_way() -> None:
    # Both tickets hold "audit log export" and the runbook too; BLOCKS joins tickets, so the tickets are
    # the topic, and the one something blocks comes first.
    b = ask("What is blocking the audit log export work?")
    assert b.anchors == (("Ticket:QRY-234", "title"), ("Ticket:QRY-112", "title"))
    assert b.text.splitlines() == [
        'Read "audit log export" as 2 Tickets: QRY-234, QRY-112.',
        "QRY-234 (Ticket: Audit log export goes to the wrong address)"
        " <-BLOCKS- QRY-49 (Ticket: Report filter loses the column order)",
        "Nothing -BLOCKS-> QRY-112 (Ticket: Audit log export ignores the date filter) in this region.",
    ]


def test_a_decision_topic_reads_report_as_a_title_word_not_as_reported_by() -> None:
    assert lines("What did we decide about the report filter?") == [
        'Read "report filter" as 1 Decision: D-273.',
        "D-273 (Decision: For the report filter, we keep the column order)"
        " -DECIDED_BY-> kit (Person: Kit Marsh)",
        "D-273 -DECIDED_IN-> QRY-49 (Ticket: Report filter loses the column order)",
    ]


def test_who_decided_reads_the_item_the_verb_joins_to_a_person() -> None:
    # "report filter" is held by a ticket, a decision and a commit; only DECIDED_BY reaches a person.
    b = ask("Who decided about the report filter?")
    assert b.anchors == (("Decision:D-273", "title"),)
    assert b.text.splitlines() == [
        'Read "report filter" as 1 Decision: D-273.',
        "D-273 (Decision: For the report filter, we keep the column order)"
        " -DECIDED_BY-> kit (Person: Kit Marsh)",
    ]


def test_a_second_part_never_tells_a_link_the_first_part_told() -> None:
    assert lines("What did we decide about the report filter, and who decided it?") == lines(
        "What did we decide about the report filter?"
    )


def test_words_no_title_holds_fall_to_the_guess_as_before() -> None:
    b = ask("What is blocking the weather work?")
    assert b.text.startswith(GUESSED_LINE)
    assert "Read " not in b.text


def test_a_hidden_items_title_words_name_nothing() -> None:
    q = "What is blocking the budget sign-off work?"
    assert ask(q).text.startswith(GUESSED_LINE)
    assert "LDR-13" not in ask(q).text
    # With LDR-13 in the region, the same words name it.
    assert ask(q, leave_out=()).anchors == (("Ticket:LDR-13", "title"),)


# The relation asked ------------------------------------------------------------------------------------


def test_a_verb_that_names_a_type_by_another_word_trims_the_brief_to_it() -> None:
    assert lines("Who owns QRY-49?") == [
        "QRY-49 (Ticket: Report filter loses the column order) -ASSIGNED_TO-> juno (Person: Juno Hale)",
    ]


def test_a_verbs_type_that_finds_nothing_leaves_the_brief_as_it_was() -> None:
    # TLY-46 has no ASSIGNED_TO link: the brief stays the whole one an unread verb gave.
    assert lines("Who owns TLY-46?") == [
        "TLY-46 (Ticket: Dunning email uses the wrong time zone) -REPORTED_BY-> priya (Person: Priya Penn)",
    ]


def test_links_that_fan_out_among_the_found_items_are_not_told() -> None:
    # QRY-49 has BLOCKS and RELATES_TO links to other tickets; neither was asked.
    assert lines("Which ticket was D-273 decided in?") == [
        "D-273 (Decision: For the report filter, we keep the column order)"
        " -DECIDED_IN-> QRY-49 (Ticket: Report filter loses the column order)",
    ]


def test_a_link_that_replaces_one_found_is_still_told() -> None:
    # SUPERSEDES: no decision replaces two, so a newer decision that replaces the one found is told.
    assert lines("Which decisions were made in QRY-49?") == [
        "QRY-49 (Ticket: Report filter loses the column order)"
        " <-DECIDED_IN- D-273 (Decision: For the report filter, we keep the column order)",
        "D-301 (Decision: Saved views keep their own sort) -SUPERSEDES-> D-273",
    ]


def test_the_count_of_chains_not_shown_comes_after_every_chain_it_counts() -> None:
    # Sixteen decisions made in QRY-49 (and D-273) and a newer one that replaces the first: the first
    # MAX_CHAINS chains, then the line that replaces one of them, then the count of the rest, last, so it
    # never reads as the heading of the chain under it.
    decisions = [f"Decision:D-{i:03}" for i in range(1, 17)]
    titles = {
        **MORE_TITLES,
        **{d: f"Choice number {d[-3:]} for the report filter" for d in decisions},
        "Decision:D-302": "Saved views keep the first choice",
    }
    links = [
        *MORE_LINKS,
        *((d, "DECIDED_IN", "Ticket:QRY-49") for d in decisions),
        ("Decision:D-302", "SUPERSEDES", "Decision:D-001"),
    ]
    members = [i for i in titles if i not in HIDDEN]
    links = [x for x in links if x[0] in members and x[2] in members]
    g = RegionGraph.build(members, lambda i: i.partition(":")[0], links, lambda *_: True)
    lex = Lexicon.build({i: titles[i] for i in members})
    briefer = Briefer(
        graph=g, lex=lex, schema_types=MORE_TYPES, allowed_types=MORE_TYPES, labels=LABELS, ends=MORE_ENDS
    )
    b = briefer.brief(
        "Which decisions were made in QRY-49?", fields=lambda ids: {}, search=lambda q: "Commit:5c28098788"
    )
    got = b.text.splitlines()
    assert len(got) == MAX_CHAINS + 2
    assert all(" <-DECIDED_IN- " in line for line in got[:MAX_CHAINS])
    assert got[MAX_CHAINS] == "D-302 (Decision: Saved views keep the first choice) -SUPERSEDES-> D-001"
    assert got[-1] == f"({17 - MAX_CHAINS} more chains not shown.)"
