"""An item's status in its gist, and the line a closed blocker gets (``brief_status`` and its hooks in
``brief.py``), on tiny graphs.

The world: tasks that block one another (T-1 to T-5, and T-9 alone), people they are assigned to, a doc,
two decisions and an area. ``SHAPES`` asks it a question of every shape the brief has. Its texts were
recorded from the brief before statuses existed (which reads "what blocks T-2" as the links that end at
T-2): with no label showing a status field, every one must still be exactly that, byte for byte.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

import pytest

from edgewise import brief as briefing
from edgewise import brief_rank, brief_status
from edgewise.brief import Brief, Briefer, Lexicon
from edgewise.connect import RegionGraph
from edgewise.lifecycle import LifeView

Link = tuple[str, str, str]

LINKS: list[Link] = [
    ("Task:T-1", "BLOCKS", "Task:T-2"),
    ("Task:T-3", "BLOCKS", "Task:T-2"),
    ("Task:T-2", "BLOCKS", "Task:T-4"),
    ("Task:T-4", "BLOCKS", "Task:T-5"),
    ("Task:T-1", "ASSIGNED_TO", "Person:ann"),
    ("Task:T-2", "ASSIGNED_TO", "Person:bob"),
    ("Task:T-9", "ASSIGNED_TO", "Person:bob"),
    ("Task:T-3", "REFERENCES", "Doc:D-1"),
    ("Decision:DC-1", "DECIDED_IN", "Task:T-2"),
    ("Decision:DC-2", "REPLACES", "Decision:DC-1"),
    ("Decision:DC-1", "IN_AREA", "Area:billing"),
]
TITLES = {
    "Task:T-1": "Export drops the last row",
    "Task:T-2": "Report filter loses the column order",
    "Task:T-3": "Payment retry is late by a day",
    "Task:T-4": "Audit log export ignores the date filter",
    "Task:T-5": "Release notes page is blank",
    "Task:T-9": "Search bar stops after an update",
    "Person:ann": "Ann Lee",
    "Person:bob": "Bob Ray",
    "Doc:D-1": "Retry policy",
    "Decision:DC-1": "Retry payments the next day",
    "Decision:DC-2": "Retry payments within the hour",
}
ENDS = {
    "BLOCKS": (frozenset({"Task"}), frozenset({"Task"})),
    "ASSIGNED_TO": (frozenset({"Task"}), frozenset({"Person"})),
    "REFERENCES": (frozenset({"Task"}), frozenset({"Doc"})),
    "DECIDED_IN": (frozenset({"Decision"}), frozenset({"Task"})),
    "REPLACES": (frozenset({"Decision"}), frozenset({"Decision"})),
    "IN_AREA": (frozenset({"Decision"}), frozenset({"Area"})),
}
LABELS = ("Area", "Decision", "Doc", "Person", "Task")
STATUS = {
    "Task:T-1": "done",
    "Task:T-2": "in progress",
    "Task:T-3": "open",
    "Task:T-4": "Cancelled",
    "Task:T-5": "backlog",
    "Task:T-9": "open",
}
# What the scope shows of each label: ``SHOWN`` holds a status field, ``HIDDEN`` the same labels without one.
HIDDEN: dict[str, tuple[str, ...]] = {
    "Task": ("title", "priority"),
    "Person": ("name",),
    "Doc": ("title",),
    "Decision": ("title",),
    "Area": ("name",),
}
SHOWN = {**HIDDEN, "Task": ("title", "priority", "status")}

# Every shape, with the text the brief gave before statuses existed (recorded from that code).
SHAPES: list[tuple[str, str, str]] = [
    (
        "What blocks T-2?",
        "typed",
        "T-2 (Task: Report filter loses the column order) <-BLOCKS- T-1 (Task: Export drops the last row)\n"
        "T-2 <-BLOCKS- T-3 (Task: Payment retry is late by a day)",
    ),
    (
        "Who is T-1 assigned to?",
        "typed",
        "T-1 (Task: Export drops the last row) -ASSIGNED_TO-> ann (Person: Ann Lee)",
    ),
    (
        "How is T-1 related to T-5?",
        "linked",
        "Chain, 3 links, 2 between:\n"
        "T-1 (Task: Export drops the last row) -BLOCKS-> T-2 (Task: Report filter loses the column order)"
        " -BLOCKS-> T-4 (Task: Audit log export ignores the date filter) -BLOCKS-> T-5 (Task: Release notes"
        " page is blank)",
    ),
    (
        "What links T-1, T-3 and D-1?",
        "join",
        "All 3 meet at T-3 (Task: Payment retry is late by a day):\n"
        "T-1 (Task: Export drops the last row) -BLOCKS-> T-2 (Task: Report filter loses the column order)"
        " <-BLOCKS- T-3\n"
        "D-1 (Doc: Retry policy) <-REFERENCES- T-3",
    ),
    (
        "How many tasks block T-2?",
        "count",
        "Count: 3 Task, each linked to T-2 (Task: Report filter loses the column order) by BLOCKS: T-1, T-3,"
        " T-4.",
    ),
    (
        "Which task blocks the most tasks?",
        "rank",
        "Ranked, counted in this region only (its members and the links between them; nothing outside"
        " counts): each Task by the distinct Task X with Task -BLOCKS-> X; most first.\n"
        "Tied for the most, with 1 each: 4 Task: T-1, T-2, T-3, T-4.\n"
        "T-1 (Task: Export drops the last row): 1\n"
        "T-2 (Task: Report filter loses the column order): 1\n"
        "T-3 (Task: Payment retry is late by a day): 1\n"
        "T-4 (Task: Audit log export ignores the date filter): 1\n"
        "T-5 (Task: Release notes page is blank): 0\n"
        "... and 1 more Task with 0, tied at the cut.",
    ),
    (
        "What blocks T-9?",
        "none",
        "Nothing -BLOCKS-> T-9 (Task: Search bar stops after an update) in this region.",
    ),
    (
        "Which decision was T-4 decided in?",
        "none",
        "T-4 (Task: Audit log export ignores the date filter): no DECIDED_IN link leads to a Decision in this"
        " region.",
    ),
    (
        "What is the final task T-1 blocks?",
        "typed",
        "Nothing -BLOCKS-> T-1 (Task: Export drops the last row) in this region.\n"
        "T-1 -BLOCKS-> T-2 (Task: Report filter loses the column order) -BLOCKS-> T-4 -BLOCKS-> T-5 (Task:"
        " Release notes page is blank)\n"
        "T-5 -BLOCKS-> nothing in this region: the chain from T-1 ends at T-5.",
    ),
    (
        "Which decision was T-2 decided in?",
        "typed",
        "T-2 (Task: Report filter loses the column order) <-DECIDED_IN- DC-1 (Decision: Retry payments the"
        " next day)\n"
        "DC-2 (Decision: Retry payments within the hour) -REPLACES-> DC-1",
    ),
    (
        "Which tasks reference D-1?",
        "typed",
        "D-1 (Doc: Retry policy) <-REFERENCES- T-3 (Task: Payment retry is late by a day)\n"
        "T-3 -BLOCKS-> T-2 (Task: Report filter loses the column order)\n"
        "T-1 (Task: Export drops the last row) -BLOCKS-> T-2\n"
        "T-2 -BLOCKS-> T-4 (Task: Audit log export ignores the date filter)\n"
        "T-4 -BLOCKS-> T-5 (Task: Release notes page is blank)",
    ),
    (
        "Which area is T-4 in?",
        "reach",
        "T-4 (Task: Audit log export ignores the date filter) <-BLOCKS- T-2 (Task: Report filter loses the"
        " column order) <-DECIDED_IN- DC-1 (Decision: Retry payments the next day) -IN_AREA-> billing"
        " (Area).",
    ),
]


class Fields:
    """A ``fields`` callable over fixed rows that counts its calls and keeps the ids each was asked for.
    It returns every row it holds for an id, the status among them, whatever the scope shows: what keeps a
    hidden field out of the brief is the brief's own choice of field, which these tests check."""

    def __init__(self, rows: Mapping[str, Mapping[str, object]]) -> None:
        self.rows = {i: dict(r) for i, r in rows.items()}
        self.asked: list[list[str]] = []

    def __call__(self, ids: list[str]) -> dict[str, dict[str, object]]:
        self.asked.append(list(ids))
        return {i: dict(self.rows.get(i, {})) for i in ids}


def task_rows(status: Mapping[str, str] = STATUS) -> dict[str, dict[str, object]]:
    return {i: {"priority": "high", "status": s} for i, s in status.items()}


def region(
    links: Sequence[Link] = LINKS, titles: Mapping[str, str] = TITLES
) -> tuple[RegionGraph, dict[str, str]]:
    ids = sorted({a for a, _, _ in links} | {b for _, _, b in links} | set(titles))
    return RegionGraph.build(ids, lambda i: i.partition(":")[0], list(links), lambda *_: True), {
        i: titles.get(i, "") for i in ids
    }


def briefer(
    field_names: Mapping[str, Sequence[str]] | None,
    *,
    links: Sequence[Link] = LINKS,
    titles: Mapping[str, str] = TITLES,
    ends: Mapping[str, tuple[frozenset[str], frozenset[str]]] = ENDS,
    labels: Sequence[str] = LABELS,
) -> Briefer:
    g, gists = region(links, titles)
    return Briefer(
        graph=g,
        lex=Lexicon.build(gists),
        schema_types=tuple(ends),
        allowed_types=tuple(ends),
        labels=tuple(labels),
        ends=dict(ends),
        field_names={k: tuple(v) for k, v in (field_names or {}).items()},
    )


def ask(b: Briefer, question: str, fields: Fields, *, budget: int = briefing.BUDGET_CHARS) -> Brief:
    return b.brief(question, fields=fields, budget=budget)


# Nothing changes where no label shows a status field ------------------------------------------------------


@pytest.mark.parametrize(("question", "shape", "text"), SHAPES, ids=[q for q, _, _ in SHAPES])
def test_a_region_with_no_status_field_briefs_byte_for_byte_as_before(
    question: str, shape: str, text: str
) -> None:
    for names in (None, HIDDEN):
        fields = Fields(task_rows())
        b = ask(briefer(names), question, fields)
        assert (b.shape, b.text) == (shape, text)
        assert fields.asked == []  # no status field to read: nothing is read for one


@pytest.mark.parametrize(("question", "shape", "text"), SHAPES, ids=[q for q, _, _ in SHAPES])
def test_build_without_field_names_is_the_old_path(question: str, shape: str, text: str) -> None:
    b = briefer(SHOWN)
    p = briefing.plan(
        question,
        b.lex,
        b.graph,
        schema_types=b.schema_types,
        allowed_types=b.allowed_types,
        labels=b.labels,
    )
    p.ends = b.ends
    if p.ask is not None:
        p.ask = brief_rank.settle(p.ask, b.ends)
    fields = Fields(task_rows())
    assert briefing.build(p, b.graph, b.lex, fields=fields).text == text
    assert fields.asked == []


# The gist ----------------------------------------------------------------------------------------------


def test_the_status_closes_the_gist_after_the_title() -> None:
    b = ask(briefer(SHOWN), "Who is T-1 assigned to?", Fields(task_rows()))
    assert b.text == "T-1 (Task: Export drops the last row · done) -ASSIGNED_TO-> ann (Person: Ann Lee)"


def test_a_cut_title_keeps_the_whole_status() -> None:
    long = "Export of the quarterly audit report drops every row after the first thousand"
    titles = {**TITLES, "Task:T-1": long}
    b = ask(briefer(SHOWN, titles=titles), "Who is T-1 assigned to?", Fields(task_rows()))
    cut = long[: briefing.GIST_CHARS - 3].rstrip() + "..."
    assert b.text == f"T-1 (Task: {cut} · done) -ASSIGNED_TO-> ann (Person: Ann Lee)"


def test_an_item_with_no_title_keeps_the_same_form() -> None:
    titles = {**TITLES, "Task:T-1": ""}
    b = ask(briefer(SHOWN, titles=titles), "Who is T-1 assigned to?", Fields(task_rows()))
    assert b.text == "T-1 (Task · done) -ASSIGNED_TO-> ann (Person: Ann Lee)"


def test_the_value_is_written_as_stored_with_white_space_folded() -> None:
    rows = task_rows({**STATUS, "Task:T-1": "  Waiting \n on​   review "})
    b = ask(briefer(SHOWN), "Who is T-1 assigned to?", Fields(rows))
    assert b.text.startswith("T-1 (Task: Export drops the last row · Waiting on review) ")


def test_an_item_with_no_status_value_keeps_its_old_gist() -> None:
    for value in ("", None, "   "):
        rows = task_rows()
        rows["Task:T-1"]["status"] = value
        b = ask(briefer(SHOWN), "Who is T-1 assigned to?", Fields(rows))
        assert b.text == "T-1 (Task: Export drops the last row) -ASSIGNED_TO-> ann (Person: Ann Lee)"


def test_the_status_rides_on_the_first_mention_only() -> None:
    b = ask(briefer(SHOWN), "What blocks T-2?", Fields(task_rows()))
    assert b.text == (
        "T-2 (Task: Report filter loses the column order · in progress) <-BLOCKS- T-1 (Task: Export"
        " drops the last row · done)\n"
        "T-2 <-BLOCKS- T-3 (Task: Payment retry is late by a day · open)\n"
        "T-1 is done, so it no longer blocks T-2."
    )


def test_a_badge_keeps_its_place_and_the_status_follows_the_title() -> None:
    g, gists = region()
    view = LifeView.build("region", as_of="2026-12-01", tier={"Task:T-1": "verified"})
    b = Briefer.for_view(
        g,
        view,
        gists,
        schema_types=tuple(ENDS),
        allowed_types=tuple(ENDS),
        labels=LABELS,
        ends=ENDS,
        field_names=SHOWN,
    )
    out = b.brief("Who is T-1 assigned to?", fields=Fields(task_rows()))
    assert out.text == (
        "T-1 (Task, verified: Export drops the last row · done) -ASSIGNED_TO-> ann (Person: Ann Lee)"
    )


# Which field, and the fence ---------------------------------------------------------------------------


def test_status_is_read_before_state_and_a_label_with_neither_has_none() -> None:
    assert brief_status.status_fields(
        {
            "Ticket": ("title", "status", "priority"),
            "PullRequest": ("title", "state"),
            "ADR": ("title", "state", "status"),
            "Person": ("name",),
        }
    ) == {"Ticket": "status", "PullRequest": "state", "ADR": "status"}
    assert brief_status.status_fields(None) == {}


def test_a_label_that_shows_state_has_its_state_in_the_gist() -> None:
    links = [("PullRequest:PR-1", "FIXES", "Issue:7"), ("PullRequest:PR-2", "FIXES", "Issue:7")]
    titles = {"PullRequest:PR-1": "Retry the payment", "PullRequest:PR-2": "Retry again", "Issue:7": "Late"}
    ends = {"FIXES": (frozenset({"PullRequest"}), frozenset({"Issue"}))}
    names = {"PullRequest": ("title", "state"), "Issue": ("title", "state", "status")}
    rows = {
        "PullRequest:PR-1": {"state": "merged", "status": "not shown"},
        "PullRequest:PR-2": {"state": "open"},
        "Issue:7": {"state": "open", "status": "triaged"},
    }
    b = briefer(names, links=links, titles=titles, ends=ends, labels=("Issue", "PullRequest"))
    out = ask(b, "Which pull requests fix issue 7?", Fields(rows))
    assert out.text == (
        "#7 (Issue: Late · triaged) <-FIXES- PR-1 (PullRequest: Retry the payment · merged)\n"
        "#7 <-FIXES- PR-2 (PullRequest: Retry again · open)"
    )


def test_a_status_the_scope_hides_never_prints() -> None:
    # The scope shows no status field of a Task, though every row holds one: nothing is read for it, and
    # the text is the old one, closed blocker and all.
    fields = Fields(task_rows())
    b = ask(briefer(HIDDEN), "What blocks T-2?", fields)
    assert b.text == SHAPES[0][2]
    assert "done" not in b.text
    assert "·" not in b.text
    assert fields.asked == []
    # A label that shows it next to one that does not: only the shown one's status is read and written.
    names = {**HIDDEN, "Person": ("name", "status")}
    rows: dict[str, dict[str, object]] = {**task_rows(), "Person:ann": {"status": "away"}}
    fields = Fields(rows)
    b = ask(briefer(names), "Who is T-1 assigned to?", fields)
    assert b.text == "T-1 (Task: Export drops the last row) -ASSIGNED_TO-> ann (Person: Ann Lee · away)"
    assert fields.asked == [["Person:ann"]]


def test_the_status_is_read_fresh_for_every_brief() -> None:
    b = briefer(SHOWN)
    rows = task_rows()
    fields = Fields(rows)
    assert "· done)" in ask(b, "Who is T-1 assigned to?", fields).text
    fields.rows["Task:T-1"]["status"] = "reopened"
    assert ask(b, "Who is T-1 assigned to?", fields).text.startswith(
        "T-1 (Task: Export drops the last row · reopened) "
    )
    assert len(fields.asked) == 2


# Batching -----------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("question", "shape", "text"), SHAPES, ids=[q for q, _, _ in SHAPES])
def test_every_shape_reads_its_statuses_in_one_call(question: str, shape: str, text: str) -> None:
    fields = Fields(task_rows())
    b = ask(briefer(SHOWN), question, fields)
    assert b.shape == shape
    assert len(fields.asked) == 1, fields.asked
    asked = fields.asked[0]
    assert all(i.startswith("Task:") for i in asked)  # only labels that show a status are read
    # Every item a gist names was read in that call (and no gist goes without its status).
    for i in b.nodes:
        if i.startswith("Task:") and f"{briefing.written(i)} (Task" in b.text:
            assert i in asked
            assert f"· {STATUS[i]})" in b.text


def test_the_texts_with_statuses() -> None:
    b = briefer(SHOWN)
    got = {q: ask(b, q, Fields(task_rows())).text for q, _, _ in SHAPES}
    assert got["How is T-1 related to T-5?"] == (
        "Chain, 3 links, 2 between:\n"
        "T-1 (Task: Export drops the last row · done) -BLOCKS-> T-2 (Task: Report filter loses the"
        " column order · in progress) -BLOCKS-> T-4 (Task: Audit log export ignores the date filter ·"
        " Cancelled) -BLOCKS-> T-5 (Task: Release notes page is blank · backlog)\n"
        "T-1 is done, so it no longer blocks T-2.\n"
        "T-4 is Cancelled, so it no longer blocks T-5."
    )
    assert got["How many tasks block T-2?"] == (
        "Count: 3 Task, each linked to T-2 (Task: Report filter loses the column order · in progress) by"
        " BLOCKS: T-1, T-3, T-4.\n"
        "T-1 is done, so it no longer blocks T-2."
    )
    assert got["Which task blocks the most tasks?"].splitlines()[2:4] == [
        "T-1 (Task: Export drops the last row · done): 1",
        "T-2 (Task: Report filter loses the column order · in progress): 1",
    ]
    assert got["What is the final task T-1 blocks?"] == (
        "Nothing -BLOCKS-> T-1 (Task: Export drops the last row · done) in this region.\n"
        "T-1 -BLOCKS-> T-2 (Task: Report filter loses the column order · in progress) -BLOCKS-> T-4"
        " -BLOCKS-> T-5 (Task: Release notes page is blank · backlog)\n"
        "T-1 is done, so it no longer blocks T-2.\n"
        "T-4 is Cancelled, so it no longer blocks T-5.\n"
        "T-5 -BLOCKS-> nothing in this region: the chain from T-1 ends at T-5."
    )
    assert got["Which tasks reference D-1?"] == (
        "D-1 (Doc: Retry policy) <-REFERENCES- T-3 (Task: Payment retry is late by a day · open)\n"
        "T-3 -BLOCKS-> T-2 (Task: Report filter loses the column order · in progress)\n"
        "T-1 (Task: Export drops the last row · done) -BLOCKS-> T-2\n"
        "T-2 -BLOCKS-> T-4 (Task: Audit log export ignores the date filter · Cancelled)\n"
        "T-4 -BLOCKS-> T-5 (Task: Release notes page is blank · backlog)\n"
        "T-1 is done, so it no longer blocks T-2.\n"
        "T-4 is Cancelled, so it no longer blocks T-5."
    )
    assert got["Which area is T-4 in?"] == (
        "T-4 (Task: Audit log export ignores the date filter · Cancelled) <-BLOCKS- T-2 (Task: Report"
        " filter loses the column order · in progress) <-DECIDED_IN- DC-1 (Decision: Retry payments the"
        " next day) -IN_AREA-> billing (Area)."
    )


def test_an_item_no_shape_foresaw_costs_one_call_of_its_own() -> None:
    fields = Fields(task_rows())
    st = brief_status.Statuses(fields, {"Task": "status"})
    st.prefetch(["Task:T-1", "Task:T-2", "Person:ann", "Task:T-1"])
    assert fields.asked == [["Task:T-1", "Task:T-2"]]  # once, the ids of labels with a status only
    assert (st.get("Task:T-1"), st.get("Person:ann"), st.calls) == ("done", "", 1)
    assert st.get("Task:T-3") == "open"
    assert st.calls == 2
    st.prefetch(["Task:T-1", "Task:T-3"])  # all read already: no call
    assert st.calls == 2


# A closed blocker --------------------------------------------------------------------------------------


def test_a_closed_blocker_says_it_no_longer_blocks_each_item_it_blocks() -> None:
    links = [
        *LINKS,
        ("Task:T-1", "BLOCKS", "Task:T-4"),
        ("Task:T-6", "BLOCKS", "Task:T-1"),
    ]
    status = {**STATUS, "Task:T-6": "open"}
    b = ask(briefer(SHOWN, links=links), "What does T-1 block?", Fields(task_rows(status)))
    assert b.text == (
        "T-1 (Task: Export drops the last row · done) -BLOCKS-> T-2 (Task: Report filter loses the column"
        " order · in progress)\n"
        "T-1 -BLOCKS-> T-4 (Task: Audit log export ignores the date filter · Cancelled)\n"
        "T-1 is done, so it no longer blocks T-2 or T-4."
    )


def test_the_line_names_only_items_whose_blocking_link_is_shown() -> None:
    # T-1 also blocks T-4, but this brief shows no such link: the line names T-2 only.
    links = [*LINKS, ("Task:T-1", "BLOCKS", "Task:T-4")]
    b = ask(briefer(SHOWN, links=links), "What blocks T-2?", Fields(task_rows()))
    assert b.text.splitlines()[-1] == "T-1 is done, so it no longer blocks T-2."
    assert "T-4" not in b.text.splitlines()[-1]


@pytest.mark.parametrize("value", ["cancelled", "Canceled", "CLOSED", "Won't Fix", "wont_fix", "Resolved"])
def test_every_closed_value_counts(value: str) -> None:
    b = ask(briefer(SHOWN), "What blocks T-2?", Fields(task_rows({**STATUS, "Task:T-1": value})))
    assert b.text.splitlines()[-1] == f"T-1 is {value}, so it no longer blocks T-2."


@pytest.mark.parametrize("value", ["open", "in progress", "in review", "backlog", "blocked", "done soon"])
def test_an_open_blocker_gets_no_line(value: str) -> None:
    b = ask(briefer(SHOWN), "What blocks T-2?", Fields(task_rows({**STATUS, "Task:T-1": value})))
    assert "no longer blocks" not in b.text


def test_a_blocked_by_type_reads_its_target_as_the_blocker() -> None:
    links = [("Issue:I-1", "BLOCKED_BY", "Issue:I-2"), ("Issue:I-1", "BLOCKED_BY", "Issue:I-3")]
    ends = {"BLOCKED_BY": (frozenset({"Issue"}), frozenset({"Issue"}))}
    rows = {
        "Issue:I-1": {"state": "open"},
        "Issue:I-2": {"state": "closed"},
        "Issue:I-3": {"state": "open"},
    }
    titles = {"Issue:I-1": "Login fails", "Issue:I-2": "Token expires", "Issue:I-3": "Clock skew"}
    b = briefer({"Issue": ("title", "state")}, links=links, titles=titles, ends=ends, labels=("Issue",))
    out = ask(b, "What is I-1 blocked by?", Fields(rows))
    assert out.text == (
        "I-1 (Issue: Login fails · open) -BLOCKED_BY-> I-2 (Issue: Token expires · closed)\n"
        "I-1 -BLOCKED_BY-> I-3 (Issue: Clock skew · open)\n"
        "I-2 is closed, so it no longer blocks I-1."
    )
    # The blocked item being closed says nothing of the link: I-1 closed, its blockers open.
    rows = {**rows, "Issue:I-1": {"state": "closed"}, "Issue:I-2": {"state": "open"}}
    assert "no longer blocks" not in ask(b, "What is I-1 blocked by?", Fields(rows)).text


def test_a_link_the_budget_cut_says_nothing() -> None:
    b = briefer(SHOWN)
    full = ask(b, "What blocks T-2?", Fields(task_rows()))
    lines = full.text.splitlines()
    assert lines[-1] == "T-1 is done, so it no longer blocks T-2."
    # A budget that keeps the chains but not the line: the line is cut and counted like any other.
    room = sum(len(x) + 1 for x in lines[:-1]) + 5
    cut = ask(b, "What blocks T-2?", Fields(task_rows()), budget=room)
    assert cut.text == "\n".join([*lines[:-1], "(1 more lines not shown.)"])
    # A budget that keeps only the first chain: the line never stands without the chain it speaks of.
    first = ask(b, "What blocks T-2?", Fields(task_rows()), budget=len(lines[0]) + 1)
    assert first.text.splitlines() == [lines[0], "(2 more lines not shown.)"]


def test_a_type_without_the_word_block_draws_no_line() -> None:
    links = [("Task:T-1", "PRECEDES", "Task:T-2")]
    ends = {"PRECEDES": (frozenset({"Task"}), frozenset({"Task"}))}
    b = briefer(SHOWN, links=links, ends=ends, labels=("Task",))
    out = ask(b, "What precedes T-2?", Fields(task_rows()))
    assert out.text == (
        "T-2 (Task: Report filter loses the column order · in progress) <-PRECEDES- T-1 (Task: Export"
        " drops the last row · done)"
    )


# The rules, one by one ---------------------------------------------------------------------------------


def test_block_types_are_read_by_stem() -> None:
    for t in ("BLOCKS", "BLOCKED_BY", "BLOCKING", "IS_BLOCKED_BY", "blockedBy", "Blocks", "HAS_BLOCKER"):
        assert brief_status.blocks(t), t
    for t in ("UNBLOCKS", "BLOCKCHAIN_REF", "LOCKS", "RELATES_TO", "PRECEDES"):
        assert not brief_status.blocks(t), t
    assert [brief_status.blocker_is_target(t) for t in ("BLOCKS", "BLOCKING", "BLOCKED_BY", "blockedBy")] == [
        False,
        False,
        True,
        True,
    ]


def test_closed_values() -> None:
    for v in brief_status.CLOSED:
        assert brief_status.is_closed(v)
    for v in ("Done", "won't fix", "Won\u2019t-Fix", "WONTFIX", " Completed ", "duplicate"):
        assert brief_status.is_closed(v), v
    for v in ("", "open", "in progress", "reopened", "not done", "closing"):
        assert not brief_status.is_closed(v), v


def test_status_text() -> None:
    assert brief_status.status_text("  in \t progress ") == "in progress"
    assert brief_status.status_text(3) == "3"
    for v in (None, "", True, ["done"], {"a": 1}):
        assert brief_status.status_text(v) == ""
    long = "x" * 50
    said = brief_status.status_text(long)
    assert len(said) == brief_status.STATUS_CHARS
    assert said.endswith("...")


def test_closed_line() -> None:
    assert brief_status.closed_line("A", "done", ["B"]) == "A is done, so it no longer blocks B."
    assert brief_status.closed_line("A", "done", ["B", "C"]) == "A is done, so it no longer blocks B or C."
    assert (
        brief_status.closed_line("A", "done", ["B", "C", "D"])
        == "A is done, so it no longer blocks B, C or D."
    )
