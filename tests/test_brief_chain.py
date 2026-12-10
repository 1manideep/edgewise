"""Chains past the typed walk (``edgewise.brief_chain`` and its hooks in ``brief._one``), on tiny graphs.

Each graph is built here, with labels taken from the id (``File:a.rs`` is a File). The schema the
questions are read against is ``ENDS`` below: a small repository world (pull requests merged as commits,
commits touching files, files in modules, releases including commits, ADRs superseding ADRs, and an
``AFFECTS`` type the region never shows).
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence

from edgewise import brief as briefing
from edgewise import brief_chain
from edgewise.brief import Brief, Lexicon, Plan
from edgewise.connect import RegionGraph

ENDS: Mapping[str, tuple[frozenset[str], frozenset[str]]] = {
    t: (frozenset(a), frozenset(b))
    for t, a, b in [
        ("FIXES", {"PullRequest"}, {"Issue"}),
        ("MENTIONS", {"Issue", "PullRequest"}, {"Issue", "PullRequest"}),
        ("MERGED_AS", {"PullRequest"}, {"Commit"}),
        ("TOUCHES", {"Commit"}, {"File"}),
        ("IN_MODULE", {"File"}, {"Module"}),
        ("INCLUDES", {"Release"}, {"Commit"}),
        ("AUTHORED_BY", {"Commit", "Issue", "PullRequest"}, {"Person"}),
        ("SUPERSEDES", {"ADR"}, {"ADR"}),
        ("REFERENCES", {"ADR", "PullRequest"}, {"ADR"}),
        ("AFFECTS", {"Issue"}, {"File", "Module"}),  # in the schema, never in a region here
    ]
}

Link = tuple[str, str, str]


def graph(links: Iterable[Link], members: Iterable[str] | None = None) -> RegionGraph:
    """The region graph of ``links`` (every link walkable both ways), over ``members`` when given: a
    region that leaves an item out holds none of its links."""
    links = list(links)
    ids = set(members) if members is not None else {a for a, _, _ in links} | {b for _, _, b in links}
    return RegionGraph.build(sorted(ids), lambda i: i.partition(":")[0], links, lambda *_: True)


def run(
    g: RegionGraph,
    anchor: str,
    kind: str,
    types: Sequence[str] = (),
    *,
    mentions: Mapping[str, int] | None = None,
    guessed: bool = False,
    to_end: bool = False,
    budget: int = briefing.BUDGET_CHARS,
) -> Brief:
    """The brief ``brief.build`` gives one anchor asking for ``kind`` (none when empty) along ``types``
    (each named once); ``to_end`` when the question asks for the far end of a chain."""
    p = Plan(
        anchors=[anchor],
        qualifiers=[],
        types=list(types),
        mentions=dict(mentions or dict.fromkeys(types, 1)),
        kinds=[kind] if kind else [],
        count=False,
        values=[],
        guessed=guessed,
        to_end=to_end,
    )
    p.ends = ENDS
    lex = Lexicon.build(dict.fromkeys(g.ids, ""))
    return briefing.build(p, g, lex, fields=lambda ids: {}, budget=budget)


def names(text: str) -> set[str]:
    """The words of ``text`` an id can be written as, without the marks that close a sentence."""
    return {w.rstrip(".:") for w in re.findall(r"[\w./:-]+", text)}


def pr_world() -> list[Link]:
    """PR-1 fixes issue 7; merged as commit c1, which touches two files in two modules; release v1
    includes c1. PR-2 only mentions issue 7; it is merged as c2, in release v2."""
    return [
        ("PullRequest:PR-1", "FIXES", "Issue:7"),
        ("PullRequest:PR-1", "MERGED_AS", "Commit:c1"),
        ("Commit:c1", "TOUCHES", "File:src/a.rs"),
        ("Commit:c1", "TOUCHES", "File:src/b.rs"),
        ("File:src/a.rs", "IN_MODULE", "Module:core"),
        ("File:src/b.rs", "IN_MODULE", "Module:cli"),
        ("Release:v1", "INCLUDES", "Commit:c1"),
        ("PullRequest:PR-2", "MENTIONS", "Issue:7"),
        ("PullRequest:PR-2", "MERGED_AS", "Commit:c2"),
        ("Release:v2", "INCLUDES", "Commit:c2"),
    ]


# Reach: the asked kind in up to four links ----------------------------------------------------------------


def test_two_links_name_every_file_of_the_merge_commit() -> None:
    b = run(graph(pr_world()), "PullRequest:PR-1", "File")
    assert b.shape == "reach"
    assert b.text == "PR-1 (PullRequest) -MERGED_AS-> c1 (Commit) -TOUCHES-> 2 Files: src/a.rs, src/b.rs."
    assert ("PullRequest:PR-1", "MERGED_AS", "Commit:c1") in b.edges
    assert ("Commit:c1", "TOUCHES", "File:src/b.rs") in b.edges
    assert set(b.nodes) == {"PullRequest:PR-1", "Commit:c1", "File:src/a.rs", "File:src/b.rs"}


def test_three_links_from_an_issue_to_the_release_of_its_fix() -> None:
    b = run(graph(pr_world()), "Issue:7", "Release", ["FIXES"])
    assert (
        b.text == "#7 (Issue) <-FIXES- PR-1 (PullRequest) -MERGED_AS-> c1 (Commit) <-INCLUDES- v1 (Release)."
    )
    assert "v2" not in names(b.text)  # PR-2 only mentions the issue: the named FIXES wins


def test_four_links_to_modules_when_the_question_names_the_route() -> None:
    # AFFECTS joins Issue and Module in the schema, but the question names FIXES (out of the issue) and
    # IN_MODULE (into the module): it describes the route, so the chain answers.
    b = run(graph(pr_world()), "Issue:7", "Module", ["FIXES", "IN_MODULE"])
    assert b.shape == "reach"
    lines = b.text.splitlines()
    assert lines[0] == "#7 (Issue): 2 Modules, 4 links away: cli, core."
    assert lines[1] == "#7 <-FIXES- PR-1 (PullRequest) -MERGED_AS-> c1 (Commit), then:"
    assert lines[2:] == ["  -TOUCHES-> src/a.rs -IN_MODULE-> core", "  -TOUCHES-> src/b.rs -IN_MODULE-> cli"]


def test_named_types_win_over_a_shorter_chain_without_them() -> None:
    links = [
        *pr_world(),
        ("Issue:7", "MENTIONS", "PullRequest:PR-3"),
        ("Release:v3", "INCLUDES", "Commit:c3"),
    ]
    links.append(("PullRequest:PR-3", "MERGED_AS", "Commit:c3"))
    g = graph(links)
    found = brief_chain.reach(g, g.index["Issue:7"], lambda n: g.labels[n] == "Release", frozenset({"FIXES"}))
    assert found is not None
    assert [g.ids[n] for n in found.ends] == ["Release:v1"]
    unnamed = brief_chain.reach(g, g.index["Issue:7"], lambda n: g.labels[n] == "Release", frozenset())
    assert unnamed is not None
    assert [g.ids[n] for n in unnamed.ends] == ["Release:v1", "Release:v2", "Release:v3"]


def test_a_named_type_no_chain_uses_leaves_the_honest_none() -> None:
    # Issue 8 has no fix: a chain through MENTIONS would reach a release, but the question asks for the fix.
    links = [
        ("PullRequest:PR-2", "MENTIONS", "Issue:8"),
        ("PullRequest:PR-2", "MERGED_AS", "Commit:c2"),
        ("Release:v2", "INCLUDES", "Commit:c2"),
    ]
    b = run(graph(links), "Issue:8", "Release", ["FIXES"])
    assert b.shape == "none"
    assert b.text == "#8 (Issue): no FIXES link leads to a Release in this region."


def test_a_direct_type_the_anchor_lacks_is_the_answer() -> None:
    # INCLUDES joins a commit to its release directly: a commit no release includes says so, even though
    # a sibling commit's release is three links away.
    links = [
        ("Commit:c9", "TOUCHES", "File:x.rs"),
        ("Commit:c1", "TOUCHES", "File:x.rs"),
        ("Release:v1", "INCLUDES", "Commit:c1"),
        ("PullRequest:PR-1", "MERGED_AS", "Commit:c9"),
    ]
    b = run(graph(links), "Commit:c9", "Release")
    assert b.shape == "none"
    assert "v1" not in names(b.text)
    # The same for a pull request with no merge commit, asked for its commit along the named type.
    b2 = run(
        graph([*links, ("PullRequest:PR-5", "MENTIONS", "PullRequest:PR-1")]), "PullRequest:PR-5", "Commit"
    )
    assert b2.shape == "none"


def test_a_hidden_direct_type_is_not_replaced_by_a_guess() -> None:
    # "Which issues affect module core?": AFFECTS is not in the region, and the one named type (IN_MODULE,
    # from the word "module") leaves the module but never arrives at an issue: no chain stands in.
    b = run(graph(pr_world()), "Module:core", "Issue", ["IN_MODULE"])
    assert b.shape == "none"
    assert "7" not in names(b.text)


def test_hubs_are_doors_not_hallways() -> None:
    links = [("Commit:big", "TOUCHES", f"File:f{i}.rs") for i in range(80)]
    links += [("PullRequest:PR-1", "MERGED_AS", "Commit:big")]
    g = graph(links)
    assert g.hub[g.index["Commit:big"]]
    b = run(g, "PullRequest:PR-1", "File")
    assert b.shape == "none"
    assert b.text == "PR-1 (PullRequest): no link to a File in this region."
    # A hub may end a chain: a release that includes 80 commits is still the release of one of them.
    big = [("Release:big", "INCLUDES", f"Commit:k{i}") for i in range(80)]
    g2 = graph([*big, ("PullRequest:PR-2", "MERGED_AS", "Commit:k3")])
    assert g2.hub[g2.index["Release:big"]]
    b2 = run(g2, "PullRequest:PR-2", "Release")
    assert b2.text == "PR-2 (PullRequest) -MERGED_AS-> k3 (Commit) <-INCLUDES- big (Release)."


def test_a_search_guess_is_not_walked_further() -> None:
    b = run(graph(pr_world()), "PullRequest:PR-1", "File", guessed=True)
    assert b.shape == "none"
    assert "src/a.rs" not in names(b.text)


def test_the_old_line_stays_where_one_link_reaches_the_kind() -> None:
    b = run(graph(pr_world()), "Commit:c1", "File")
    assert b.shape == "typed"
    assert b.text.splitlines() == ["c1 (Commit) -TOUCHES-> src/a.rs (File)", "c1 -TOUCHES-> src/b.rs (File)"]


# The fence ---------------------------------------------------------------------------------------------


def test_a_region_without_the_middle_item_has_no_chain_through_it() -> None:
    links = pr_world()
    members = {a for a, _, _ in links} | {b for _, _, b in links}
    g = graph(links, members - {"Commit:c1"})
    b = run(g, "PullRequest:PR-1", "File")
    assert b.shape == "none"
    assert not names(b.text) & {"c1", "src/a.rs", "src/b.rs"}
    found = brief_chain.reach(g, g.index["Issue:7"], lambda n: g.labels[n] == "Release", frozenset({"FIXES"}))
    assert found is None


def test_counts_and_lists_hold_members_only() -> None:
    links = pr_world()
    members = {a for a, _, _ in links} | {b for _, _, b in links}
    g = graph(links, members - {"File:src/b.rs"})
    b = run(g, "PullRequest:PR-1", "File")
    assert b.text == "PR-1 (PullRequest) -MERGED_AS-> c1 (Commit) -TOUCHES-> src/a.rs (File)."
    assert "File:src/b.rs" not in b.nodes
    assert all("File:src/b.rs" not in e for e in b.edges)
    m = run(g, "Issue:7", "Module", ["FIXES", "IN_MODULE"])
    assert "cli" not in names(m.text)
    assert "2 Modules" not in m.text


# Many ends, inside the budget ---------------------------------------------------------------------------


def test_many_ends_are_all_named_within_the_budget() -> None:
    files = [f"File:src/module_{i:02}/file_with_a_long_name.rs" for i in range(40)]
    links = [(f, "IN_MODULE", "Module:core") for f in files]
    b = run(graph(links), "Module:core", "File")
    assert len(b.text) <= briefing.BUDGET_CHARS
    listed = [f for f in files if f.partition(":")[2] in names(b.text)]
    rest = re.search(r"and (\d+) more", b.text)
    assert rest is not None
    assert len(listed) + int(rest.group(1)) == 40  # every file named, or counted in the rest
    assert len(listed) > briefing.MAX_CHAINS  # more than one long chain a line could have shown
    assert b.text.startswith("core (Module) <-IN_MODULE- 40 Files: src/module_00/file_with_a_long_name.rs, ")


def test_many_ends_through_many_middles_are_named_once_each() -> None:
    links: list[Link] = []
    for c in range(8):
        links.append((f"Commit:c{c}", "TOUCHES", "File:x.rs"))
        for r in range(3):
            links.append((f"Release:v{c}.{r}", "INCLUDES", f"Commit:c{c}"))
    b = run(graph(links), "File:x.rs", "Release", ["TOUCHES", "INCLUDES"])
    first = b.text.splitlines()[0]
    assert first.startswith("x.rs (File): 24 Releases, 2 links away: v0.0, v0.1, v0.2, v1.0, ")
    assert all(f"v{c}.{r}" in names(first) for c in range(8) for r in range(3))
    assert "x.rs <-TOUCHES- c0 <-INCLUDES- 3 Releases: v0.0, v0.1, v0.2" in b.text
    assert len(b.text) <= briefing.BUDGET_CHARS


def test_few_ends_keep_the_old_lines() -> None:
    links = [(f"File:f{i}.rs", "IN_MODULE", "Module:core") for i in range(3)]
    b = run(graph(links), "Module:core", "File")
    assert b.text.splitlines() == [
        "core (Module) <-IN_MODULE- f0.rs (File)",
        "core <-IN_MODULE- f1.rs (File)",
        "core <-IN_MODULE- f2.rs (File)",
    ]


def test_a_tight_budget_still_counts_every_end() -> None:
    links = [(f"File:f{i:02}.rs", "IN_MODULE", "Module:core") for i in range(30)]
    b = run(graph(links), "Module:core", "File", budget=120)
    assert len(b.text) <= 120
    shown = len(re.findall(r"f\d\d\.rs", b.text))
    more = re.search(r"and (\d+) more", b.text)
    assert more is not None
    assert shown + int(more.group(1)) == 30


# Same-kind chains to their end -------------------------------------------------------------------------


def supersede(pairs: Iterable[tuple[int, int]]) -> list[Link]:
    """``(new, old)``: ADR-new supersedes ADR-old."""
    return [(f"ADR:ADR-{a}", "SUPERSEDES", f"ADR:ADR-{b}") for a, b in pairs]


def test_the_chain_is_followed_to_the_item_nothing_supersedes() -> None:
    g = graph(supersede([(2, 1), (3, 2), (4, 3), (5, 4)]))
    b = run(g, "ADR:ADR-2", "ADR", ["SUPERSEDES"], to_end=True)
    assert b.text.splitlines() == [
        "ADR-2 (ADR) -SUPERSEDES-> ADR-1 (ADR)",
        "ADR-1 -SUPERSEDES-> nothing in this region: the chain from ADR-2 ends at ADR-1.",
        "ADR-2 <-SUPERSEDES- ADR-3 <-SUPERSEDES- ADR-4 <-SUPERSEDES- ADR-5 (ADR)",
        "Nothing in this region -SUPERSEDES-> ADR-5: the chain from ADR-2 ends at ADR-5.",
    ]
    assert ("ADR:ADR-5", "SUPERSEDES", "ADR:ADR-4") in b.edges


def test_two_tops_are_both_told() -> None:
    g = graph(supersede([(2, 1), (3, 1), (4, 2)]))
    b = run(g, "ADR:ADR-1", "ADR", ["SUPERSEDES"], to_end=True)
    assert b.text.splitlines() == [
        "ADR-1 (ADR) -SUPERSEDES-> nothing in this region.",
        "ADR-1 <-SUPERSEDES- ADR-2 <-SUPERSEDES- ADR-4 (ADR)",
        "ADR-1 <-SUPERSEDES- ADR-3 (ADR)",
        "Nothing in this region -SUPERSEDES-> ADR-3 or ADR-4: the chain from ADR-1 ends at each.",
    ]


def test_a_cycle_ends_and_says_so() -> None:
    g = graph(supersede([(2, 1), (3, 2), (1, 3)]))
    b = run(g, "ADR:ADR-1", "ADR", ["SUPERSEDES"], to_end=True)
    assert b.text.splitlines() == [
        "ADR-1 (ADR) -SUPERSEDES-> ADR-3 -SUPERSEDES-> ADR-2 -SUPERSEDES-> ADR-1 (a loop)",
        "The SUPERSEDES links from ADR-1 loop; no item in this region ends the chain.",
        "ADR-1 <-SUPERSEDES- ADR-2 <-SUPERSEDES- ADR-3 <-SUPERSEDES- ADR-1 (a loop)",
        "The SUPERSEDES links from ADR-1 loop; no item in this region ends the chain.",
    ]
    walk = brief_chain.chain_to_end(g, g.index["ADR:ADR-1"], "SUPERSEDES", True, lambda n: True)
    assert walk is not None
    assert walk.stops == ["loop"]


def test_a_chain_the_old_walk_told_whole_is_unchanged() -> None:
    g = graph(supersede([(2, 1), (3, 2)]))
    b = run(g, "ADR:ADR-2", "ADR", ["SUPERSEDES"], to_end=True)
    assert b.text.splitlines() == ["ADR-2 (ADR) -SUPERSEDES-> ADR-1 (ADR)", "ADR-2 <-SUPERSEDES- ADR-3 (ADR)"]


def test_a_web_is_left_to_the_typed_walk() -> None:
    g = graph(supersede([(k, 1) for k in range(2, 12)] + [(20, 2)]))
    assert brief_chain.chain_to_end(g, g.index["ADR:ADR-1"], "SUPERSEDES", True, lambda n: True) is None
    b = run(g, "ADR:ADR-1", "ADR", ["SUPERSEDES"], to_end=True)
    assert "ends at" not in b.text


def test_the_end_of_a_chain_is_a_member() -> None:
    links = supersede([(2, 1), (3, 2), (4, 3)])
    members = {a for a, _, _ in links} | {b for _, _, b in links}
    g = graph(links, members - {"ADR:ADR-4"})
    b = run(g, "ADR:ADR-1", "ADR", ["SUPERSEDES"], to_end=True)
    assert "ADR-4" not in names(b.text)
    assert "Nothing in this region -SUPERSEDES-> ADR-3: the chain from ADR-1 ends at ADR-3." in b.text


def test_the_end_of_a_chain_with_no_kind_asked() -> None:
    # "Where does the chain of SUPERSEDES links from ADR-2 end?" asks no kind: SUPERSEDES joins ADRs.
    g = graph(supersede([(2, 1), (3, 2), (4, 3)]))
    b = run(g, "ADR:ADR-2", "", ["SUPERSEDES"], to_end=True)
    assert "Nothing in this region -SUPERSEDES-> ADR-4: the chain from ADR-2 ends at ADR-4." in b.text
    # A type the schema does not have joining the anchor's kind to itself is left to the typed walk.
    g = graph([("PullRequest:1", "MERGED_AS", "Commit:c1"), ("PullRequest:2", "MERGED_AS", "Commit:c1")])
    b = run(g, "PullRequest:1", "", ["MERGED_AS"], to_end=True)
    assert b.text == "#1 (PullRequest) -MERGED_AS-> c1 (Commit)"


def test_the_next_link_only_when_the_question_does_not_ask_for_the_end() -> None:
    # "Which tickets block T-2?" wants the blockers, not the blockers' blockers.
    g = graph([("Ticket:T-3", "BLOCKS", "Ticket:T-2"), ("Ticket:T-4", "BLOCKS", "Ticket:T-3")])
    b = run(g, "Ticket:T-2", "Ticket", ["BLOCKS"])
    assert b.text == "T-2 (Ticket) <-BLOCKS- T-3 (Ticket)"


def test_the_words_that_ask_for_the_end_of_a_chain() -> None:
    from edgewise.walker import stem

    def asks(question: str) -> bool:
        return brief_chain.asks_for_end(stem(w) for w in re.findall(r"[A-Za-z]+", question))

    assert asks("Following the chain of superseding ADRs from ADR-16, which ADR is the current one?")
    assert asks("Which ADR is in force today, after ADR-16 was replaced?")
    assert asks("Where do the SUPERSEDES links from ADR-16 end?")
    assert not asks("Which tickets block QRY-49?")
    assert not asks("Which ADR supersedes ADR-16?")
