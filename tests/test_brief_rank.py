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
    b = ask("Which person is the author of the most issues?")
    assert "X -AUTHORED_BY- Person either way" in b.text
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
