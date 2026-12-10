"""Keys a question writes another way than stored, and keys it writes that name nothing here
(``brief_keys``), on a small hand-made tracker.

The fence tests build a region that leaves an item out and check that a question naming it reads exactly
as a question naming an item that never existed: the tables are built from members only.
"""

from __future__ import annotations

from collections.abc import Sequence

import pytest

from edgewise import brief_keys
from edgewise.brief import GUESSED_LINE, NOTHING_LINE, Brief, Briefer, Lexicon
from edgewise.connect import RegionGraph

LABELS = ("Ticket", "Person", "Project", "Doc", "Decision", "Commit")
TYPES = ("BLOCKS", "ASSIGNED_TO", "REPORTED_BY", "IN_PROJECT", "REFERENCES", "DECIDED_BY", "FIXES")
ENDS = {
    "BLOCKS": (frozenset({"Ticket"}), frozenset({"Ticket"})),
    "ASSIGNED_TO": (frozenset({"Ticket"}), frozenset({"Person"})),
    "REPORTED_BY": (frozenset({"Ticket"}), frozenset({"Person"})),
    "IN_PROJECT": (frozenset({"Ticket"}), frozenset({"Project"})),
    "REFERENCES": (frozenset({"Ticket", "Doc"}), frozenset({"Doc", "Ticket"})),
    "DECIDED_BY": (frozenset({"Decision"}), frozenset({"Person"})),
    "FIXES": (frozenset({"Commit"}), frozenset({"Ticket"})),
}
LINKS = [
    ("Ticket:QRY-112", "BLOCKS", "Ticket:QRY-49"),
    ("Ticket:TLY-7", "BLOCKS", "Ticket:QRY-49"),
    ("Ticket:QRY-49", "BLOCKS", "Ticket:QRY-234"),
    ("Ticket:LDR-13", "BLOCKS", "Ticket:QRY-49"),
    ("Ticket:QRY-49", "ASSIGNED_TO", "Person:juno"),
    ("Ticket:QRY-112", "ASSIGNED_TO", "Person:bram"),
    ("Ticket:QRY-49", "IN_PROJECT", "Project:QRY"),
    ("Ticket:QRY-112", "IN_PROJECT", "Project:QRY"),
    ("Ticket:TLY-7", "IN_PROJECT", "Project:TLY"),
    ("Doc:docs/billing/payment-retries.md", "REFERENCES", "Ticket:TLY-7"),
    ("Doc:docs/exports/readme.md", "REFERENCES", "Ticket:QRY-49"),
    ("Doc:docs/mobile/readme.md", "REFERENCES", "Ticket:QRY-234"),
    ("Decision:D-7", "DECIDED_BY", "Person:kit"),
    ("Commit:5c28098788", "FIXES", "Ticket:QRY-112"),
]
TITLES = {
    "Ticket:QRY-49": "Report filter loses the column order",
    "Ticket:QRY-112": "Audit log export ignores the date filter",
    "Ticket:QRY-234": "Audit log export goes to the wrong address",
    "Ticket:TLY-7": "Payment retry is late by a day",
    "Ticket:LDR-13": "Budget sign-off for the report filter work",
    "Person:juno": "Juno Hale",
    "Person:bram": "Bram Oduya",
    "Person:kit": "Kit Marsh",
    "Project:QRY": "Exports and reports",
    "Project:TLY": "Billing",
    "Doc:docs/billing/payment-retries.md": "Payment retries",
    "Doc:docs/exports/readme.md": "Exports readme",
    "Doc:docs/mobile/readme.md": "Mobile readme",
    "Decision:D-7": "Keep the column order in saved filters",
    "Commit:5c28098788": "Refactor report filter handling",
}


def region(
    leave_out: Sequence[str] = (), titles: dict[str, str] | None = None
) -> tuple[RegionGraph, Lexicon]:
    titles = TITLES if titles is None else titles
    every = sorted({a for a, _, _ in LINKS} | {b for _, _, b in LINKS} | set(titles))
    members = [i for i in every if i not in leave_out and i in titles]
    links = [x for x in LINKS if x[0] in members and x[2] in members]
    g = RegionGraph.build(members, lambda i: i.partition(":")[0], links, lambda *_: True)
    return g, Lexicon.build({i: t for i, t in titles.items() if i in members})


def no_fields(ids: list[str]) -> dict[str, dict[str, object]]:
    return {}


def ask(question: str, *, leave_out: Sequence[str] = (), titles: dict[str, str] | None = None) -> Brief:
    g, lex = region(leave_out, titles)
    b = Briefer(graph=g, lex=lex, schema_types=TYPES, allowed_types=TYPES, labels=LABELS, ends=ENDS)
    return b.brief(question, fields=no_fields, search=lambda q: "Commit:5c28098788")


# Variants ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "written", ["QRY-49", "qry-49", "qry 49", "Qry 49", "QRY49", "qry49", "qry_49", "QRY #49", "QRY - 49"]
)
def test_a_tracker_key_written_another_way_names_its_item(written: str) -> None:
    b = ask(f"Which tickets is {written} blocked by?")
    assert b.anchors == (("Ticket:QRY-49", "key"),)
    assert b.text == ask("Which tickets is QRY-49 blocked by?").text
    assert not b.text.startswith(GUESSED_LINE)


def test_a_variant_at_the_end_of_a_sentence_and_beside_marks() -> None:
    assert ask("Who owns qry 49?").anchors == (("Ticket:QRY-49", "key"),)
    assert ask('Who owns "qry49".').anchors == (("Ticket:QRY-49", "key"),)
    assert ask("(qry 49) who owns it").anchors == (("Ticket:QRY-49", "key"),)


@pytest.mark.parametrize("written", ["qry 49th", "qry 49.5", "subqry 49", "docs/qry 49", "qry 4900"])
def test_words_that_only_look_like_a_variant_name_nothing(written: str) -> None:
    b = ask(f"Who owns {written}?")
    assert "Ticket:QRY-49" not in dict(b.anchors)


def test_two_keys_with_one_prefix_and_number_make_the_variant_name_neither() -> None:
    titles = {**TITLES, "Ticket:QRY-049": "Another ticket, numbered with a zero"}
    assert ask("Who owns qry 49?", titles=titles).anchors[0][1] == "search"
    # The keys as stored still name their own items.
    assert ask("Who owns QRY-49?", titles=titles).anchors == (("Ticket:QRY-49", "key"),)
    assert ask("Who owns QRY-049?", titles=titles).anchors == (("Ticket:QRY-049", "key"),)


def test_a_key_as_stored_wins_over_a_variant_of_another() -> None:
    titles = {**TITLES, "Ticket:QRY49": "A key written with no dash"}
    assert ask("Who owns QRY49?", titles=titles).anchors == (("Ticket:QRY49", "key"),)


def test_variants_and_tails_are_built_from_keys_in_lower_case() -> None:
    v = brief_keys.Variants.of(["QRY-49", "qry-49", "D-7", "d-7", "docs/a.md", "5c28098788"])
    assert v.key("Qry", "049") == "qry-49"
    assert v.key("d", "7") == "d-7"
    assert v.prefixes == frozenset({"qry", "d"})
    t = brief_keys.Tails.of(["docs/Billing/Payment-Retries.md", "docs/a.md", "docs/b/a.md"])
    assert t.key("payment-retries.md") == "docs/billing/payment-retries.md"
    assert t.key("Billing/Payment-Retries.MD") == "docs/billing/payment-retries.md"
    assert t.key("a.md") is None  # two keys end with it
    assert t.key("b/a.md") == "docs/b/a.md"
    assert t.key("payment-retries") is None  # a bare word is never a path


# Path tails -------------------------------------------------------------------------------------------


def test_a_doc_path_written_by_its_tail_names_its_doc() -> None:
    for written in ("payment-retries.md", "billing/payment-retries.md", "docs/billing/payment-retries.md"):
        b = ask(f"Which tickets does {written} reference?")
        assert b.anchors == (("Doc:docs/billing/payment-retries.md", "key"),), written
        assert "TLY-7" in b.text


def test_a_tail_two_docs_share_names_neither() -> None:
    b = ask("Which tickets does readme.md reference?")
    assert not any(a.startswith("Doc:") for a, _ in b.anchors)
    assert ask("Which tickets does exports/readme.md reference?").anchors == (
        ("Doc:docs/exports/readme.md", "key"),
    )


# Keys that name nothing here ---------------------------------------------------------------------------


def test_a_key_of_a_known_prefix_that_names_nothing_is_said_plainly() -> None:
    b = ask("Who is assigned QRY-9999?")
    lines = b.text.splitlines()
    assert lines[0] == NOTHING_LINE
    assert lines[1] == "Not in this region: QRY-9999."
    assert lines[2] == "Closest match: 5c28098788 (Commit: Refactor report filter handling)."
    assert "no " not in b.text.replace("Nothing", "")
    assert b.anchors == ()


def test_a_key_that_names_nothing_beside_one_that_names_an_item() -> None:
    b = ask("Does QRY-49 block QRY-9999?")
    assert b.text.splitlines()[0] == "Not in this region: QRY-9999."
    assert b.anchors[0][0] == "Ticket:QRY-49"


@pytest.mark.parametrize(
    ("question", "word"),
    [
        ("Who approved ABC-13?", "ABC-13"),
        ("Who approved qry 9999?", "qry 9999"),
        ("Where is docs/billing/refunds.md?", "docs/billing/refunds.md"),
        ("Who wrote refunds.md?", "refunds.md"),
        ("What did commit 0a1b2c3d4e change?", "0a1b2c3d4e"),
    ],
)
def test_what_reads_as_a_key(question: str, word: str) -> None:
    assert f"Not in this region: {word}." in ask(question).text


@pytest.mark.parametrize(
    "question",
    [
        "Is the export UTF8 safe?",  # capitals joined to the number by nothing
        "Does it run on Python 3?",
        "Which tickets are in OS 14?",  # capitals joined by a space, an unknown prefix
        "What does sign-in do?",
        "Who wrote the notes.txt file?",  # an extension no member key has
        "What is deadbeef?",  # hex with no digit
    ],
)
def test_what_does_not_read_as_a_key(question: str) -> None:
    b = ask(question)
    assert "Not in this region" not in b.text
    assert b.text.startswith(GUESSED_LINE)


def test_a_hidden_key_reads_exactly_as_a_missing_one() -> None:
    """The fence: LDR-13 left out of the region reads as XYZ-13 that never existed, word for word, in
    every way it can be written."""
    for hidden, missing in (("LDR-13", "XYZ-13"), ("ldr 13", "xyz 13"), ("LDR13", "XYZ13")):
        left = ask(f"Which tickets does {hidden} block?", leave_out=["Ticket:LDR-13"])
        never = ask(f"Which tickets does {missing} block?", leave_out=["Ticket:LDR-13"])
        assert left.text == never.text.replace(missing, hidden)
        assert left.nodes == never.nodes
        assert "Ticket:LDR-13" not in left.nodes
        assert "LDR-13 (" not in left.text
    # And with the item in the region, every way names it.
    for written in ("LDR-13", "ldr 13", "LDR13"):
        assert ask(f"Which tickets does {written} block?").anchors == (("Ticket:LDR-13", "key"),)


# A closest match is named, never told what it lacks ----------------------------------------------------


def test_a_closest_match_gets_no_line_about_what_it_lacks() -> None:
    b = ask("Which tickets block the mobile release?")
    assert b.text.startswith(GUESSED_LINE)
    assert "no BLOCKS link" not in b.text
    assert "leads to" not in b.text
    assert "Nothing -BLOCKS->" not in b.text
    assert "-> nothing" not in b.text
    assert b.text.splitlines()[1] == "5c28098788 (Commit: Refactor report filter handling)"


def test_a_closest_match_still_shows_the_links_it_has() -> None:
    b = ask("Which ticket was fixed by the cleanup from last spring?")  # no item's words: a guess
    assert b.text.startswith(GUESSED_LINE)
    assert "5c28098788 (Commit: Refactor report filter handling) -FIXES-> QRY-112" in b.text


def test_a_commit_named_by_its_title_words_and_label_is_no_guess() -> None:
    b = ask("Which ticket was fixed by the report filter refactor commit?")
    assert b.anchors == (("Commit:5c28098788", "title"),)
    assert b.text.startswith("5c28098788 (Commit: Refactor report filter handling) -FIXES-> QRY-112")


def test_a_key_two_keys_share_is_no_handle_of_a_project() -> None:
    titles = {**TITLES, "Ticket:QRY-049": "Another ticket, numbered with a zero"}
    b = ask("Who owns qry 49?", titles=titles)
    assert "Project:QRY" not in dict(b.anchors)


def test_a_named_item_keeps_its_negative_lines() -> None:
    b = ask("Which tickets does QRY-234 block?")
    assert b.text == (
        "QRY-234 (Ticket: Audit log export goes to the wrong address) -BLOCKS-> nothing in this region."
    )
    b = ask("Which tickets is QRY-112 blocked by?")
    assert b.text == (
        "Nothing -BLOCKS-> QRY-112 (Ticket: Audit log export ignores the date filter) in this region."
    )


# An item the region holds always resolves by its key; only one outside it is "not in this region" --------
# A small repository: README.md's title, "Relate", is also the first part of every path under relate/.

TOUCHED = "relate/relate-executor/src/exec/join/varlen.rs"
VARLEN = f"File:{TOUCHED}"
CHANGE = "File:.changes/793-wasm-randomuuid-clock.md"
SHIPPED = "Commit:872866d3622d12933d394b5eb6885cdb899b9550"
EARLY = "Commit:4a860f6f9b8d30a46563a98b1ef22006b27f7501"
REPO_LABELS = ("File", "Doc", "Commit", "Release", "PullRequest", "ADR")
REPO_TYPES = ("TOUCHES", "INCLUDES", "MERGED_AS", "CITES", "SUPERSEDES")
REPO_ENDS = {
    "TOUCHES": (frozenset({"Commit"}), frozenset({"File", "Doc"})),
    "INCLUDES": (frozenset({"Release"}), frozenset({"Commit"})),
    "MERGED_AS": (frozenset({"PullRequest"}), frozenset({"Commit"})),
    "CITES": (frozenset({"PullRequest"}), frozenset({"ADR"})),
    "SUPERSEDES": (frozenset({"ADR"}), frozenset({"ADR"})),
}
REPO_LINKS = [
    (SHIPPED, "TOUCHES", VARLEN),
    (SHIPPED, "TOUCHES", CHANGE),
    (SHIPPED, "TOUCHES", "File:relate/relate-executor/src/exec/mod.rs"),
    (EARLY, "TOUCHES", "File:.changes/700-older-note.md"),
    (EARLY, "TOUCHES", "Doc:README.md"),
    ("Release:v1.5.0", "INCLUDES", SHIPPED),
    ("Release:v0.1.0", "INCLUDES", EARLY),
    ("PullRequest:709", "MERGED_AS", SHIPPED),
    ("PullRequest:709", "CITES", "ADR:ADR-0310"),
    ("ADR:ADR-0311", "SUPERSEDES", "ADR:ADR-0310"),
]
REPO_TITLES = {
    VARLEN: "",
    CHANGE: "",
    "File:relate/relate-executor/src/exec/mod.rs": "",
    "File:.changes/700-older-note.md": "",
    "Doc:README.md": "Relate",
    SHIPPED: "feat(planner): cost-based strategy selection",
    EARLY: "chore(playground): move the playground",
    "Release:v1.5.0": "",
    "Release:v0.1.0": "",
    "PullRequest:709": "Pick the join strategy by cost",
    "ADR:ADR-0310": "Join strategies",
    "ADR:ADR-0311": "Join strategies, by cost",
}


def repo(question: str, *, leave_out: Sequence[str] = ()) -> Brief:
    members = sorted(i for i in REPO_TITLES if i not in leave_out)
    links = [x for x in REPO_LINKS if x[0] in members and x[2] in members]
    g = RegionGraph.build(members, lambda i: i.partition(":")[0], links, lambda *_: True)
    lex = Lexicon.build({i: REPO_TITLES[i] for i in members})
    b = Briefer(
        graph=g,
        lex=lex,
        schema_types=REPO_TYPES,
        allowed_types=REPO_TYPES,
        labels=REPO_LABELS,
        ends=REPO_ENDS,
    )
    return b.brief(question, fields=no_fields, search=lambda q: "Doc:README.md")


@pytest.mark.parametrize(
    ("question", "anchor"),
    [
        (
            f"Which releases include a commit that touched the file {TOUCHED}?",
            VARLEN,
        ),
        (
            f'Which "relate" releases include a commit that touched the file {TOUCHED}?',
            VARLEN,
        ),
        (
            f"Which releases include a commit that touched the file {TOUCHED}",
            VARLEN,
        ),
        ("Which commits touched the file .changes/793-wasm-randomuuid-clock.md?", CHANGE),
        ("Which commits touched .changes/793-wasm-randomuuid-clock.md?", CHANGE),
        ("What is the merge commit of pull request #709?", "PullRequest:709"),
        ("Which ADR supersedes ADR-0310?", "ADR:ADR-0310"),
        ("Which ADRs does pull request #709 cite, and which ADR supersedes ADR-0310?", "PullRequest:709"),
        ("In which release did commit 872866d362 ship?", SHIPPED),
        ("In which release did commit 872866d3622d12933d394b5eb6885cdb899b9550 ship?", SHIPPED),
    ],
)
def test_an_item_the_region_holds_resolves_by_its_key(question: str, anchor: str) -> None:
    b = repo(question)
    assert "Not in this region" not in b.text
    assert anchor in dict(b.anchors)
    assert not b.text.startswith(GUESSED_LINE)


def test_a_path_with_a_title_inside_it_is_never_said_to_be_missing() -> None:
    """Written without its label, the path keeps the old reading (README.md's title, "Relate", inside it,
    finds releases: ``test_brief_gates``), yet the brief never says the path is not here: it is."""
    b = repo(f"Which releases include a commit that touched {TOUCHED}?")
    assert "Not in this region" not in b.text


def test_the_file_written_with_its_label_names_the_file_not_a_title_inside_it() -> None:
    b = repo(f"Which releases include a commit that touched the file {TOUCHED}?")
    assert b.anchors == ((VARLEN, "key"),)
    assert "v1.5.0" in b.text
    assert "v0.1.0" not in b.text
    assert "README.md" not in b.text


def test_a_label_that_is_not_the_items_own_keeps_the_old_reading() -> None:
    b = repo(f"Which releases include a commit that touched the doc {TOUCHED}?")
    assert "Doc:README.md" in dict(b.anchors)
    assert "Not in this region" not in b.text


@pytest.mark.parametrize(
    ("hidden", "missing"),
    [
        (TOUCHED, "relate/relate-executor/src/exec/join/other.rs"),
        (".changes/793-wasm-randomuuid-clock.md", ".changes/794-never-written.md"),
    ],
)
def test_a_path_outside_the_region_reads_exactly_as_one_that_never_existed(hidden: str, missing: str) -> None:
    out = [VARLEN, CHANGE]  # a file under relate/ and one under .changes/ stay: the paths still read as paths
    for label in ("the file ", ""):
        left = repo(f"Which commits touched {label}{hidden}?", leave_out=out)
        never = repo(f"Which commits touched {label}{missing}?", leave_out=out)
        assert left.text == never.text.replace(missing, hidden)
        assert left.nodes == never.nodes
        assert f"Not in this region: {hidden}." in left.text
        assert not any(i in left.nodes for i in out)
