"""The asked kinds as a person writes them (``brief_kinds``), and the briefs for questions that name no item
(``brief_rank``): rankings over the region and title-word lookups, on small hand-made graphs.

The fence tests build a region that leaves out the item that would win (and so its links), or masks it,
and check the ranking never names it and no count includes its links: the shapes read the region graph and
the region's titles alone.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import pytest

from edgewise import brief_kinds, brief_rank
from edgewise.brief import BUDGET_CHARS, GUESSED_LINE, Brief, Briefer, Lexicon, Plan, plan
from edgewise.connect import RegionGraph

LABELS = ("Repo", "File", "Commit", "PullRequest", "Issue", "Label", "ADR", "Doc", "Person")
TYPES = ("TOUCHES", "MERGED_AS", "FIXES", "SUPERSEDES", "MENTIONS", "REFERENCES", "LABELED", "AUTHORED_BY")
ENDS = {
    "TOUCHES": (frozenset({"Commit"}), frozenset({"File"})),
    "MERGED_AS": (frozenset({"PullRequest"}), frozenset({"Commit"})),
    "FIXES": (frozenset({"PullRequest"}), frozenset({"Issue"})),
    "SUPERSEDES": (frozenset({"ADR"}), frozenset({"ADR"})),
    "MENTIONS": (frozenset({"Issue", "PullRequest", "Doc"}), frozenset({"Issue", "PullRequest"})),
    "REFERENCES": (frozenset({"ADR", "Doc", "Issue", "PullRequest"}), frozenset({"ADR", "Doc"})),
    "LABELED": (frozenset({"Issue", "PullRequest"}), frozenset({"Label"})),
    "AUTHORED_BY": (frozenset({"Issue", "PullRequest", "Commit"}), frozenset({"Person"})),
}

# A small repository. ADR:7 supersedes three ADRs, ADR:3 two; ADR:9 is superseded by two. PullRequest:20 is
# mentioned by two issues and a doc, and mentions three items itself; File:a.rs is touched by three
# commits; ann wrote three issues, bob one issue and two pull requests.
LINKS = [
    ("ADR:ADR-7", "SUPERSEDES", "ADR:ADR-1"),
    ("ADR:ADR-7", "SUPERSEDES", "ADR:ADR-2"),
    ("ADR:ADR-7", "SUPERSEDES", "ADR:ADR-4"),
    ("ADR:ADR-3", "SUPERSEDES", "ADR:ADR-9"),
    ("ADR:ADR-8", "SUPERSEDES", "ADR:ADR-9"),
    ("ADR:ADR-3", "SUPERSEDES", "ADR:ADR-5"),
    ("ADR:ADR-7", "SUPERSEDES", "ADR:ADR-7"),  # a link to itself is never "another" ADR
    ("Issue:11", "MENTIONS", "PullRequest:20"),
    ("Issue:12", "MENTIONS", "PullRequest:20"),
    ("Doc:guide.md", "MENTIONS", "PullRequest:20"),
    ("PullRequest:21", "MENTIONS", "PullRequest:20"),
    ("PullRequest:20", "MENTIONS", "Issue:13"),
    ("PullRequest:22", "MENTIONS", "Issue:11"),
    ("PullRequest:22", "MENTIONS", "Issue:12"),
    ("PullRequest:22", "MENTIONS", "Issue:13"),
    ("PullRequest:22", "MENTIONS", "PullRequest:21"),
    ("Commit:c1", "TOUCHES", "File:a.rs"),
    ("Commit:c2", "TOUCHES", "File:a.rs"),
    ("Commit:c3", "TOUCHES", "File:a.rs"),
    ("Commit:c1", "TOUCHES", "File:b.rs"),
    ("Issue:11", "AUTHORED_BY", "Person:ann"),
    ("Issue:12", "AUTHORED_BY", "Person:ann"),
    ("Issue:13", "AUTHORED_BY", "Person:ann"),
    ("Issue:14", "AUTHORED_BY", "Person:bob"),
    ("PullRequest:20", "AUTHORED_BY", "Person:bob"),
    ("PullRequest:21", "AUTHORED_BY", "Person:bob"),
    ("Issue:11", "LABELED", "Label:bug"),
    ("Issue:12", "LABELED", "Label:bug"),
    ("PullRequest:20", "LABELED", "Label:docs"),
    ("PullRequest:20", "FIXES", "Issue:14"),
]
TITLES = {
    "ADR:ADR-1": "Old storage layout",
    "ADR:ADR-2": "Old wire format",
    "ADR:ADR-3": "Observability of plans",
    "ADR:ADR-4": "Old cache policy",
    "ADR:ADR-5": "Plan cache sizes",
    "ADR:ADR-7": "Storage, wire and cache, together",
    "ADR:ADR-8": "Retained structure in the graph floor",
    "ADR:ADR-9": "Graph floor",
    "Issue:11": "Sessions drop after a restart",
    "Issue:12": "Session tokens leak in logs",
    "Issue:13": "Multisessions are slow",
    "Issue:14": "Copyright holder",
    "PullRequest:20": "fix(core): read the truncated remainder",
    "PullRequest:21": "feat: batchfacts carrier",
    "PullRequest:22": "chore(deps): bump everything",
    "Doc:guide.md": "Guide",
    "Commit:c1": "first commit",
    "Commit:c2": "second commit",
    "Commit:c3": "third commit",
    "File:a.rs": "a.rs",
    "File:b.rs": "b.rs",
    "Person:ann": "ann",
    "Person:bob": "bob",
    "Label:bug": "bug",
    "Label:docs": "docs",
}


def region(
    leave_out: Sequence[str] = (), links: Sequence[tuple[str, str, str]] = LINKS
) -> tuple[RegionGraph, Lexicon]:
    """The region graph and lexicon over every item but ``leave_out`` (the scope walks every link both
    ways), as the walker builds them: links to an item outside the region are not in the graph."""
    every = sorted({a for a, _, _ in links} | {b for _, _, b in links} | set(TITLES))
    members = [i for i in every if i not in leave_out]
    g = RegionGraph.build(members, lambda i: i.partition(":")[0], links, lambda *_: True)
    return g, Lexicon.build({i: t for i, t in TITLES.items() if i in members})


def briefer(g: RegionGraph, lex: Lexicon) -> Briefer:
    return Briefer(graph=g, lex=lex, schema_types=TYPES, allowed_types=TYPES, labels=LABELS, ends=ENDS)


def no_fields(ids: list[str]) -> dict[str, dict[str, object]]:
    return {}


def guess(question: str) -> str:
    return "Doc:guide.md"


def ask(question: str, *, leave_out: Sequence[str] = (), g: RegionGraph | None = None) -> Brief:
    if g is None:
        g, lex = region(leave_out)
    else:
        lex = Lexicon.build({i: t for i, t in TITLES.items() if g.local(i) is not None})
    return briefer(g, lex).brief(question, fields=no_fields, search=guess)


def planned(question: str, labels: Sequence[str] = LABELS) -> Plan:
    g, lex = region()
    return plan(question, lex, g, schema_types=TYPES, allowed_types=TYPES, labels=labels, search=guess)


def counts_in(text: str) -> dict[str, int]:
    """The ``name (...): count`` lines of a ranking."""
    out = {}
    for line in text.splitlines():
        m = re.fullmatch(r"(\S+)(?: \(.*\))?: (\d+)", line)
        if m:
            out[m.group(1)] = int(m.group(2))
    return out


# Reading the asked kinds --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("question", "kinds"),
    [
        ("Which pull requests fix issue #14?", ["PullRequest"]),
        ("Which Pull-Requests fixed issue #14?", ["PullRequest"]),
        ("Which PRs fix issue #14?", ["PullRequest"]),
        ("Which PR fixes issue #14?", ["PullRequest"]),
        ("Which pullrequests fix issue #14?", ["PullRequest"]),
        ("Which issues or pull requests mention PR #20?", ["Issue", "PullRequest"]),
        (
            "Which ADRs, docs, issues and pull requests reference ADR-9?",
            ["ADR", "Doc", "Issue", "PullRequest"],
        ),
        ("Which issues and/or the PRs mention PR #20?", ["Issue", "PullRequest"]),
        ("What links to issue #14: which pull requests fix it?", ["PullRequest"]),
        (
            "What links to issue #14: which issues or pull requests fix or mention it?",
            ["Issue", "PullRequest"],
        ),
        ("What does issue #14 link to?", ["Issue"]),  # the only label word says what the anchor is
        ("Who wrote issue #14?", ["Person"]),
        ("Which people wrote issue #14?", ["Person"]),
        ("Which commit touched a.rs, and which file did it touch?", ["Commit"]),
    ],
)
def test_the_asked_kinds(question: str, kinds: list[str]) -> None:
    assert planned(question).kinds == kinds


def test_a_label_is_split_at_case_changes_and_underscores_never_by_a_list() -> None:
    labels = ("HTTPServer", "pull_request", "Ticket")
    for question, kind in [
        ("Which http servers run it?", "HTTPServer"),
        ("Which HSs run it?", "HTTPServer"),
        ("Which pull request is it?", "pull_request"),
        ("Which tickets are open?", "Ticket"),
    ]:
        toks = brief_kinds.tokens(question, [])
        assert brief_kinds.asked(brief_kinds.phrases(toks, labels)) == [kind], question


def test_single_word_labels_read_as_the_first_label_word() -> None:
    # The rule the planner always had: no list, no label word before an anchor, the first label word.
    labels = ("Project", "Ticket", "Decision", "Person", "Doc", "Commit")
    for question, kind in [
        ("Which decision stands today for the ticket?", "Decision"),
        ("Who is assigned to the ticket?", "Person"),
        ("What docs are linked from the ticket?", "Doc"),
        ("Count the tickets in the project that are open.", "Ticket"),
    ]:
        toks = brief_kinds.tokens(question, [])
        assert brief_kinds.asked(brief_kinds.phrases(toks, labels)) == [kind], question


def test_tokens_mark_anchors_and_quoted_values_where_written() -> None:
    q = 'Which ticket blocks QRY-49 and the "Export fails" one?'
    at = q.index("QRY-49")
    toks = brief_kinds.tokens(q, [(at, at + 6), (q.index("Export"), q.index("Export") + 12)])
    kinds = [(t.text, t.kind) for t in toks if t.kind in ("anchor", "value")]
    assert kinds == [("QRY-49", "anchor"), ('"Export fails"', "anchor")]
    toks = brief_kinds.tokens('Which issue has "sessions" in its title?', [])
    assert [t.kind for t in toks if t.text == '"sessions"'] == ["value"]


# Rankings -----------------------------------------------------------------------------------------------


def test_active_voice_counts_the_links_the_item_starts() -> None:
    b = ask("Which ADR supersedes the most other ADRs?")
    assert b.shape == "rank"
    assert "ADR -SUPERSEDES-> X" in b.text
    assert counts_in(b.text)["ADR-7"] == 3  # its link to itself is not another ADR
    assert counts_in(b.text)["ADR-3"] == 2
    assert "The most: ADR-7, alone, with 3." in b.text
    assert "ADR:ADR-7" in b.nodes


def test_passive_voice_counts_the_links_that_end_on_the_item() -> None:
    for question in (
        "Which ADR is superseded by the most ADRs?",
        "Which ADR do the most ADRs supersede?",
        "Which is the most superseded ADR?",
        "Which ADR has the most ADRs superseding it?",
    ):
        b = ask(question)
        assert "X -SUPERSEDES-> ADR" in b.text, question
        assert "The most: ADR-9, alone, with 2." in b.text, question


def test_a_passive_type_name_turns_the_voice_around() -> None:
    # Issue -AUTHORED_BY-> Person: the person who "authored" an issue is where the link ends.
    b = ask("Who authored the most issues?")
    assert "X -AUTHORED_BY-> Person" in b.text
    assert "The most: ann, alone, with 3." in b.text
    b = ask("Which issue was authored by the most people?")
    assert "Issue -AUTHORED_BY-> X" in b.text


def test_an_unclear_voice_counts_both_ways() -> None:
    # The voice says nothing here; AUTHORED_BY ends on a person and never starts at one, so the schema's
    # ends say which way it counts (``settle``).
    b = ask("Which person is the author of the most issues?")
    assert "X -AUTHORED_BY-> Person" in b.text
    rank = brief_rank.Rank(("ADR",), (), ("SUPERSEDES",), ("both",), True)
    assert brief_rank.settle(rank, ENDS) == rank
    assert "The most: ann, alone, with 3." in b.text


def test_the_counted_kinds_are_those_after_the_superlative() -> None:
    every = ask("Which pull request is mentioned by the largest number of issues, pull requests and docs?")
    assert "distinct Issue/PullRequest/Doc X with X -MENTIONS-> PullRequest" in every.text
    assert counts_in(every.text)["#20"] == 4
    issues = ask("Which pull request is mentioned by the most issues?")
    assert counts_in(issues.text)["#20"] == 2
    anything = ask("Which pull request is mentioned the most?")
    assert "distinct item X" in anything.text
    assert counts_in(anything.text)["#20"] == 4


def test_only_the_named_types_count() -> None:
    # PullRequest:20 has links of four types; "mentions" counts MENTIONS alone.
    b = ask("Which pull request mentions the most other issues and pull requests?")
    assert "PullRequest -MENTIONS-> X" in b.text
    assert counts_in(b.text) == {"#22": 4, "#20": 1, "#21": 1}
    assert "The most: #22, alone, with 4." in b.text
    # No type named: every link the region allows, either way.
    b = ask("Which file has been changed by the most commits?")
    assert "linked to it by any link, either way" in b.text
    assert "The most: a.rs, alone, with 3." in b.text


def test_ties_are_told_plainly() -> None:
    b = ask("Which label is on the most issues and pull requests?")
    assert "The most: bug, alone, with 2." in b.text
    b = ask("Which label is on the fewest issues and pull requests?")
    assert "The fewest: docs, alone, with 1." in b.text
    links = [*LINKS, ("ADR:ADR-8", "SUPERSEDES", "ADR:ADR-6"), ("ADR:ADR-8", "SUPERSEDES", "ADR:ADR-10")]
    g, lex = region(links=links)
    b = briefer(g, lex).brief("Which ADR supersedes the most other ADRs?", fields=no_fields, search=guess)
    assert "Tied for the most, with 3 each: 2 ADR: ADR-7, ADR-8." in b.text


def test_fewest_comparatives_top_and_zero() -> None:
    b = ask("Which file has fewer commits than any other file?")
    assert "fewest first" in b.text
    assert "The fewest: b.rs, alone, with 1." in b.text
    b = ask("Which ADR supersedes more ADRs than any other ADR?")
    assert "The most: ADR-7, alone, with 3." in b.text
    b = ask("What are the top two files by commits?")
    assert list(counts_in(b.text)) == ["a.rs", "b.rs"]
    b = ask("Which doc supersedes the most ADRs?")
    assert "None of the 1 Doc in this region has such a link." in b.text


@pytest.mark.parametrize(
    "question",
    [
        "Which ADR is the most recent?",  # a date, not a count of links
        "Which ADR supersedes at most two others?",
        "Which ADR is at least as old as the guide?",
        "Make the most of the ADR log.",
        "What do most ADRs say about caching?",
    ],
)
def test_words_that_are_not_a_ranking(question: str) -> None:
    b = ask(question)
    assert b.shape != "rank"
    assert b.text.startswith(GUESSED_LINE)


def test_a_question_that_names_an_item_keeps_the_old_path() -> None:
    b = ask("Which ADR does ADR-7 supersede the most?")
    assert b.shape != "rank"
    assert not b.text.startswith("Ranked")


def test_a_ranking_stays_in_the_budget() -> None:
    long = {i: f"{t} " + "and a very long tail of words " * 8 for i, t in TITLES.items()}
    every = sorted({a for a, _, _ in LINKS} | {b for _, _, b in LINKS} | set(TITLES))
    g = RegionGraph.build(every, lambda i: i.partition(":")[0], LINKS, lambda *_: True)
    b = briefer(g, Lexicon.build(long)).brief(
        "Which top ten items have the most links?", fields=no_fields, search=guess
    )
    assert len(b.text) <= BUDGET_CHARS + 40


# Title-word lookups -------------------------------------------------------------------------------------


def test_a_title_word_lookup_finds_the_word_in_any_case() -> None:
    b = ask('Which issue has the word "sessions" in its title?')
    assert b.shape == "lookup"
    assert 'Issue titles in this region holding the word "sessions": 1.' in b.text
    assert "#11 (Issue: Sessions drop after a restart)" in b.text
    assert "13" not in b.nodes  # "Multisessions" holds it only inside a word
    b = ask('Only one ADR title contains "observability". Which ADR is it?')
    assert b.nodes == ["ADR:ADR-3"]


def test_a_lookup_falls_back_to_inside_a_word_and_says_so() -> None:
    b = ask('Which issue title has "multisess" in it?')
    assert '"multisess" inside a word (no title holds it as a word): 1.' in b.text
    assert b.nodes == ["Issue:13"]


def test_a_lookup_with_no_hit_says_so_when_it_asks_about_titles() -> None:
    b = ask('Which pull request has the word "zebra" in its title?')
    assert b.text == 'No PullRequest title in this region holds "zebra", as a word or inside one.'
    # A quoted text that no title holds, in a question about no title, is left to the old path.
    b = ask('Which issue has status "open"?')
    assert b.text.startswith(GUESSED_LINE)


def test_a_lookup_of_many_names_them_all_within_the_budget() -> None:
    titles = {f"Issue:{n}": f"Crash number {n} in the planner" for n in range(100, 160)}
    links = [(i, "AUTHORED_BY", "Person:ann") for i in titles]
    g = RegionGraph.build([*titles, "Person:ann"], lambda i: i.partition(":")[0], links, lambda *_: True)
    b = briefer(g, Lexicon.build(titles)).brief(
        'Which issues have "planner" in their title?', fields=no_fields, search=guess
    )
    assert 'holding the word "planner": 60.' in b.text
    assert "Also: " in b.text
    assert ", and 20 more." in b.text
    assert len(b.text) <= BUDGET_CHARS + 40


# The fence ----------------------------------------------------------------------------------------------


def test_a_ranking_never_names_or_counts_an_item_outside_the_region() -> None:
    # ADR-7 wins in the whole store; the region leaves it out, and with it its links.
    whole = ask("Which ADR supersedes the most other ADRs?")
    assert "The most: ADR-7, alone, with 3." in whole.text
    b = ask("Which ADR supersedes the most other ADRs?", leave_out=["ADR:ADR-7"])
    assert "ADR-7" not in b.text
    assert "ADR:ADR-7" not in b.nodes
    assert "Tied for the most, with 1 each" not in b.text
    assert counts_in(b.text)["ADR-3"] == 2
    assert "counted in this region only" in b.text
    # The passive ranking: ADR-1, ADR-2 and ADR-4 were superseded only by ADR-7, so they count 0 now.
    b = ask("Which ADR is superseded by the fewest ADRs?", leave_out=["ADR:ADR-7"])
    assert "ADR-7" not in b.text
    assert all(counts_in(b.text)[k] == 0 for k in ("ADR-1", "ADR-2", "ADR-4"))


def test_no_count_includes_a_link_to_an_item_outside_the_region() -> None:
    # PullRequest:20 is mentioned four times; leave out two of those who mention it.
    b = ask(
        "Which pull request is mentioned by the most issues, pull requests and docs?",
        leave_out=["Issue:11", "Doc:guide.md"],
    )
    assert counts_in(b.text)["#20"] == 2
    assert "Issue:11" not in b.nodes
    assert "guide.md" not in b.text


def test_a_masked_member_is_neither_ranked_nor_counted() -> None:
    # A lifecycle mask laid over the rows (``overlay``: the rows still hold the masked member's links).
    g, _ = region()
    masked = g.overlay(lambda i: i != "ADR:ADR-7")
    b = ask("Which ADR supersedes the most other ADRs?", g=masked)
    assert "ADR-7" not in b.text
    b = ask("Which ADR is superseded by the most ADRs?", g=masked)
    assert "ADR-7" not in b.text
    assert counts_in(b.text).get("ADR-1", 0) == 0


def test_counts_read_the_region_graph_alone() -> None:
    g, _ = region(leave_out=["ADR:ADR-7"])
    rank = brief_rank.Rank(("ADR",), ("ADR",), ("SUPERSEDES",), ("out",), True)
    got = {g.ids[u]: n for u, n in brief_rank.counts(rank, g)}
    assert "ADR:ADR-7" not in got
    assert got["ADR:ADR-3"] == 2
    assert got["ADR:ADR-8"] == 1


def test_a_lookup_lists_members_only_whatever_the_lexicon_knows() -> None:
    g, _ = region(leave_out=["Issue:11"])
    lex = Lexicon.build(TITLES)  # a lexicon that (wrongly) knows a non-member's title
    look = brief_rank.Lookup(("Issue",), ("sessions",))
    hits, whole = brief_rank.title_hits(look, g, lex)
    assert "Issue:11" not in hits
    assert hits == ["Issue:13"]
    assert not whole


# The voice of a link type's name ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("link_type", "voice", "way"),
    [
        ("SUPERSEDES", "active", "out"),
        ("SUPERSEDES", "passive", "in"),
        ("AUTHORED_BY", "active", "in"),
        ("AUTHORED_BY", "passive", "out"),
        ("LABELED", "active", "in"),
        ("MERGED_AS", "passive", "out"),
        ("TOUCHES", None, "both"),
    ],
)
def test_way(link_type: str, voice: str | None, way: str) -> None:
    assert brief_rank.way(link_type, voice) == way


# Review r2's findings 2 to 12 -------------------------------------------------------------------------

ONE_WORD = ("Project", "Ticket", "Decision", "Person", "Doc", "Commit")


def kinds_of(question: str, anchor: str, *, bare: bool = False) -> list[str]:
    """The asked kinds of an anchored question over one-word labels; ``bare`` says the anchor, as written,
    is a bare number or a hash."""
    at = question.index(anchor)
    toks = brief_kinds.tokens(question, [(at, at + len(anchor))])
    found = brief_kinds.phrases(toks, ONE_WORD)
    return brief_kinds.asked(found, anchored=True, anchors=[anchor], bare=lambda text: bare)


@pytest.mark.parametrize(
    ("question", "anchor", "kind"),
    [
        ("Ticket AB-4 is assigned to which person?", "AB-4", ["Ticket"]),
        ("Decision D-1 cites which docs?", "D-1", ["Decision"]),
        ("Which tickets or decisions does AB-4 block?", "AB-4", ["Ticket"]),
        ("What tickets/docs does AB-4 reference?", "AB-4", ["Ticket"]),
        ("Of the tickets, who is assigned to AB-4?", "AB-4", ["Ticket"]),
    ],
)
def test_an_anchored_question_of_one_word_labels_keeps_the_first_label_word(
    question: str, anchor: str, kind: list[str]
) -> None:
    # The planner's old reading, kept wherever the anchor's own form says what it is (finding 2).
    assert kinds_of(question, anchor) == kind


def test_the_full_reading_needs_a_label_of_several_words_a_bare_anchor_or_no_anchor() -> None:
    assert kinds_of("Ticket #4 is assigned to which person?", "4", bare=True) == ["Person"]
    assert kinds_of("Which tickets or decisions does #4 block?", "4", bare=True) == ["Ticket", "Decision"]
    toks = brief_kinds.tokens("Which tickets or decisions block the most docs?", [])
    assert brief_kinds.asked(brief_kinds.phrases(toks, ONE_WORD)) == ["Ticket", "Decision"]
    # Through the planner: "#14" is a bare number, "a.rs" a title that says what it is.
    assert planned("Issue #14 is mentioned by which docs?").kinds == ["Doc"]
    assert planned("File a.rs is touched by which commit?").kinds == ["File"]
    assert planned("Which issues or pull requests mention a.rs?").kinds == ["Issue", "PullRequest"]


@pytest.mark.parametrize(
    "question",
    [
        "Which 12 files have the most commits?",
        "List the top 12 files by commits.",
        "Which are the 12 most touched files?",
    ],
)
def test_a_number_a_ranking_writes_is_a_count_not_a_key(question: str) -> None:
    # Issue:12 has the key "12"; read as a key it would be the anchor (finding 3).
    p = planned(question)
    assert p.anchors == []
    assert isinstance(p.ask, brief_rank.Rank)
    assert p.ask.kinds == ("File",)
    assert p.ask.shown == brief_rank.MAX_SHOWN


def test_a_number_after_a_label_word_or_outside_a_ranking_is_still_a_key() -> None:
    assert planned("Which files did issue 12 touch the most?").anchors == ["Issue:12"]
    assert planned("Which 12 files does it touch?").anchors == ["Issue:12"]


def test_a_quoted_field_value_is_not_a_title_lookup() -> None:
    # "sessions" is in Issue:11's title, but the question asks of a field, not a title (finding 4).
    for question in ('How many issues have status "sessions"?', 'Which issues are in state "sessions"?'):
        b = ask(question)
        assert b.shape != "lookup", question
        assert "titles in this region" not in b.text
    assert ask('Which issue is named "sessions"?').shape == "lookup"


MERGES = [
    *LINKS,
    ("PullRequest:20", "MERGED_AS", "Commit:c1"),
    ("PullRequest:20", "MERGED_AS", "Commit:c2"),
    ("PullRequest:21", "MERGED_AS", "Commit:c3"),
]


def ask_merges(question: str, leave_out: Sequence[str] = ()) -> Brief:
    g, lex = region(leave_out, links=MERGES)
    return briefer(g, lex).brief(question, fields=no_fields, search=guess)


def test_a_participle_type_counts_the_way_its_ends_say() -> None:
    # MERGED_AS reads as passive by its name, but runs from a pull request to a commit (finding 5).
    b = ask_merges("Which pull request merged as the most commits?")
    assert "PullRequest -MERGED_AS-> X" in b.text
    assert "The most: #20, alone, with 2." in b.text
    rank = brief_rank.Rank(("Person",), (), ("AUTHORED_BY",), ("out",), True)
    assert brief_rank.settle(rank, ENDS) == brief_rank.Rank(("Person",), (), ("AUTHORED_BY",), ("in",), True)
    both = brief_rank.Rank(("ADR",), (), ("SUPERSEDES",), ("in",), True)
    assert brief_rank.settle(both, ENDS) == both  # at both ends: the voice decides


def test_a_type_the_ranked_kind_cannot_carry_is_dropped_not_counted_as_none() -> None:
    # TOUCHES never touches a pull request: the ranking counts the commits a pull request is linked to.
    b = ask_merges("Which pull request has the most commits touching files?")
    assert "None of the" not in b.text
    assert "TOUCHES" not in b.text
    assert "The most: #20, alone, with 2." in b.text


def test_a_ranking_by_ends_never_names_or_counts_an_item_outside_the_region() -> None:
    # PullRequest:20 would win; the region leaves it out, and its MERGED_AS links with it.
    b = ask_merges("Which pull request merged as the most commits?", leave_out=["PullRequest:20"])
    assert "PullRequest:20" not in b.nodes
    assert not re.search(r"\b20\b", b.text)
    assert "The most: #21, alone, with 1." in b.text
    b = ask_merges("Which commit merged as the fewest pull requests?", leave_out=["PullRequest:20"])
    assert all(n == 0 for k, n in counts_in(b.text).items() if k in ("c1", "c2"))


def wide_ties(n: int) -> tuple[RegionGraph, Lexicon]:
    """One file touched by three commits, ``n`` files by one each, with long titles."""
    files = [f"File:f{i}.rs" for i in range(n)]
    links = [("Commit:c1", "TOUCHES", "File:a.rs"), ("Commit:c2", "TOUCHES", "File:a.rs")]
    links += [("Commit:c3", "TOUCHES", "File:a.rs")] + [("Commit:c1", "TOUCHES", f) for f in files]
    titles = {i: f"{i} " + "with a long and winding title " * 6 for i in [*files, "File:a.rs"]}
    members = [*files, "File:a.rs", "Commit:c1", "Commit:c2", "Commit:c3"]
    g = RegionGraph.build(members, lambda i: i.partition(":")[0], links, lambda *_: True)
    return g, Lexicon.build(titles)


def test_the_line_that_answers_comes_before_the_rows_and_ties_at_the_cut_are_told() -> None:
    g, lex = wide_ties(9)
    b = briefer(g, lex).brief("Which file has the most commits?", fields=no_fields, search=guess)
    lines = b.text.splitlines()
    assert lines[1] == "The most: a.rs, alone, with 3."  # right after the rule (finding 7)
    assert "... and 5 more File with 1, tied at the cut." in b.text  # 4 of the 9 shown (finding 8)
    b = briefer(g, lex).brief("Which ten files have the fewest commits?", fields=no_fields, search=guess)
    assert b.text.splitlines()[1].startswith("Tied for the fewest, with 1 each: 9 File:")
    assert len(b.text) <= BUDGET_CHARS + 40


def test_a_label_word_that_names_a_type_does_not_narrow_a_ranking_of_several_kinds() -> None:
    # "label" names the Label kind and the LABELED type; in a list of kinds it is a kind (finding 9).
    b = ask("Which issue, label or pull request has the most links?")
    assert "linked to it by any link" in b.text
    assert "LABELED" not in b.text.splitlines()[0]


@pytest.mark.parametrize(
    ("question", "ranks"),
    [
        ("Which are the most advanced files?", False),  # describes the files (finding 10)
        ("What is the top issue in the repository?", False),  # a name, not a ranking
        ("Which file is touched by most commits?", True),
        ("What is the most common label?", True),
        ("Which ADR is the most superseded?", True),
        ("List the top files by commits.", True),
    ],
)
def test_superlatives_a_person_means(question: str, ranks: bool) -> None:
    assert (ask(question).shape == "rank") is ranks
