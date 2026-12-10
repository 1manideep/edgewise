"""How the planner reads the items a question names (``brief.plan``): the start of a hash key, a title
written inside a key, and a quoted value that describes the asked kind instead of naming an item.

The first part runs on a small hand-made region (no store). The second asks the real relate world, in
words of our own, the questions these rules were made for (``tests/relate_briefs.py``; it skips where
the store is not built), and checks each brief carries the answer and shows no private item.
"""

from __future__ import annotations

import tomllib
from collections.abc import Mapping
from functools import cache
from typing import Any

import pytest

from edgewise.brief import HASH_MIN, PREFIX_MIN, Brief, Briefer, Lexicon, Plan, Prefixes, plan
from edgewise.connect import RegionGraph
from tests import relate_briefs

# A small region: a repository whose README is titled like the project, a module and its file, commits
# with 40-digit keys (two share their first 7 digits), and releases of two lines.

SHA_A = "4ac1d2e3f4a5b6c7d8e9f00112233445566778899"[:40]
SHA_B = "b0b0b0b" + "1" * 33  # B and C share their first 7 digits, and differ at the 8th
SHA_C = "b0b0b0b" + "2" * 33
SHA_D = "d00d1e5" + "3" * 33  # a commit no release includes

GISTS = {
    "Doc:README.md": "Relate",
    "Module:surfaces/relate-auth": "",
    "File:surfaces/relate-auth/src/lib.rs": "",
    f"Commit:{SHA_A}": "fix(auth): refresh tokens",
    f"Commit:{SHA_B}": "chore: go client",
    f"Commit:{SHA_C}": "docs: typo",
    f"Commit:{SHA_D}": "test: more cases",
    "Person:alice": "Alice",
    "Person:bob": "Bob",
    "Release:v1.0.0": "",
    "Release:go/v1.0.0": "",
}
LINKS = [
    ("File:surfaces/relate-auth/src/lib.rs", "IN_MODULE", "Module:surfaces/relate-auth"),
    (f"Commit:{SHA_A}", "TOUCHES", "File:surfaces/relate-auth/src/lib.rs"),
    (f"Commit:{SHA_A}", "AUTHORED_BY", "Person:alice"),
    (f"Commit:{SHA_B}", "AUTHORED_BY", "Person:bob"),
    (f"Commit:{SHA_C}", "AUTHORED_BY", "Person:alice"),
    (f"Commit:{SHA_D}", "AUTHORED_BY", "Person:bob"),
    ("Release:v1.0.0", "INCLUDES", f"Commit:{SHA_A}"),
    ("Release:go/v1.0.0", "INCLUDES", f"Commit:{SHA_A}"),
    ("Release:go/v1.0.0", "INCLUDES", f"Commit:{SHA_B}"),
    ("Doc:README.md", "IN_REPO", "Repo:relate"),
]
FIELDS: dict[str, dict[str, object]] = {
    "Release:v1.0.0": {"line": "relate", "version": "1.0.0"},
    "Release:go/v1.0.0": {"line": "go", "version": "1.0.0"},
    "Release:v0.9.0": {"line": "relate", "version": "0.9.0"},  # in the store, never in the region below
    f"Commit:{SHA_A}": {"at": "2026-11-01"},
}
TYPES = ("IN_REPO", "IN_MODULE", "TOUCHES", "INCLUDES", "AUTHORED_BY")
LABELS = ("Repo", "Module", "File", "Commit", "Release", "Doc", "Person")
SHOWN = {"Release": ("tag", "line", "version"), "Commit": ("sha", "message", "at")}


class Fields:
    """The ``fields`` callable a walker passes, over ``FIELDS``, keeping every id it was asked for."""

    def __init__(self) -> None:
        self.asked: list[str] = []

    def __call__(self, ids: list[str]) -> dict[str, dict[str, object]]:
        self.asked += ids
        return {i: dict(FIELDS[i]) for i in ids if i in FIELDS}


def _briefer(
    gists: Mapping[str, str] = GISTS,
    links: list[tuple[str, str, str]] = LINKS,
    field_names: Mapping[str, tuple[str, ...]] = SHOWN,
) -> Briefer:
    ids = sorted({*gists, *(a for a, _, _ in links), *(b for _, _, b in links)})
    graph = RegionGraph.build(ids, lambda i: i.partition(":")[0], links, lambda rel, d, here, there: True)
    return Briefer(
        graph=graph,
        lex=Lexicon.build({i: gists.get(i, "") for i in ids}),
        schema_types=TYPES,
        allowed_types=TYPES,
        labels=LABELS,
        field_names=dict(field_names),
    )


def _ask(question: str, b: Briefer | None = None, fields: Fields | None = None) -> Brief:
    return (b or _briefer()).brief(question, fields=fields or Fields())


def _plan(
    question: str, b: Briefer | None = None, keys: tuple[str, ...] = (), fields: Fields | None = None
) -> Plan:
    b = b or _briefer()
    return plan(
        question,
        b.lex,
        b.graph,
        schema_types=b.schema_types,
        allowed_types=b.allowed_types,
        labels=b.labels,
        keys=keys,
        fields=fields or Fields(),
        field_names=b.field_names,
    )


# The start of a hash ----------------------------------------------------------------------------------------


def test_prefixes_find_the_one_hash_a_start_belongs_to() -> None:
    p = Prefixes.of([SHA_A, SHA_B, SHA_C, SHA_A.upper(), "862", "QRY-49", "deadbeef"])
    assert p.keys == tuple(sorted({SHA_A, SHA_B, SHA_C}))  # only keys of HASH_MIN hex digits or more
    assert p.unique(SHA_A[:PREFIX_MIN]) == SHA_A
    assert p.unique(SHA_A[:10].upper()) == SHA_A  # in any case
    assert p.unique(SHA_B[:8]) == SHA_B
    assert p.unique(SHA_B[:7]) is None  # B and C both start so: a guess either way, so neither
    assert p.unique(SHA_A[: PREFIX_MIN - 1]) is None  # too short to mean one hash
    assert p.unique(SHA_A) is None  # a whole key names itself, as written
    assert p.unique("QRY-49x") is None
    assert p.unique("zzzzzzzzz") is None
    assert Prefixes.of(["862", "QRY-49", "a" * (HASH_MIN - 1)]).keys == ()  # no hash keys, nothing found
    assert Prefixes().unique(SHA_A[:10]) is None


def test_a_short_hash_names_its_commit() -> None:
    b = _ask(f"Who is the author of commit {SHA_A[:10]}?")
    assert b.anchors == ((f"Commit:{SHA_A}", "key"),)
    assert "Person:alice" in b.nodes
    assert "Person:bob" not in b.nodes
    assert b.text.startswith(f"{SHA_A} (Commit: fix(auth): refresh tokens) -AUTHORED_BY-> alice")


def test_a_short_hash_in_keys_names_its_commit() -> None:
    p = _plan("Who wrote it?", keys=(SHA_A[:9],))
    assert p.anchors == [f"Commit:{SHA_A}"]


def test_a_start_several_hashes_share_names_none_of_them() -> None:
    p = _plan(f"Who is the author of commit {SHA_B[:7]}?")
    assert p.anchors == []
    assert not p.guessed
    b = _ask(f"Who is the author of commit {SHA_B[:7]}?")
    assert b.shape == "none"
    assert f"Commit:{SHA_B}" not in b.nodes
    assert f"Commit:{SHA_C}" not in b.nodes
    # One more digit tells them apart.
    assert _plan(f"Who is the author of commit {SHA_C[:8]}?").anchors == [f"Commit:{SHA_C}"]


def test_a_short_number_or_a_word_is_never_read_as_a_hash() -> None:
    # Six digits is below git's short form, and a word of hex letters with no hash under it names nothing.
    assert _plan(f"Who wrote {SHA_A[:6]}?").anchors == []
    assert _plan("Who wrote the defaced page?").anchors == []


def test_a_hash_written_whole_still_names_its_commit() -> None:
    assert _plan(f"Who is the author of commit {SHA_A}?").anchors == [f"Commit:{SHA_A}"]


# A title inside a key -------------------------------------------------------------------------------------


def test_a_title_inside_a_key_yields_to_the_key() -> None:
    # "Relate" (the README's title) is written inside the module's key, at word edges ("/" and "-").
    b = _ask("Which files does the module surfaces/relate-auth hold?")
    assert b.anchors == (("Module:surfaces/relate-auth", "key"),)
    assert "Doc:README.md" not in b.nodes
    assert "File:surfaces/relate-auth/src/lib.rs" in b.nodes
    p = _plan("Which module holds the file surfaces/relate-auth/src/lib.rs?")
    assert p.anchors == ["File:surfaces/relate-auth/src/lib.rs"]


def test_a_title_still_names_its_item_outside_a_key() -> None:
    assert _plan("What is in the Relate README?").anchors == ["Doc:README.md"]
    # A key-like word that names no item keeps the title inside it, as before.
    assert _plan("Which files does surfaces/relate-nothing hold?").anchors == ["Doc:README.md"]


def test_a_title_that_is_the_whole_word_or_holds_a_key_keeps_it() -> None:
    gists = {**GISTS, "Doc:notes": "relate-auth", "Doc:plan": "Ship surfaces/relate-auth soon"}
    b = _briefer(gists=gists)
    # The title is the whole word, and a key of the same words (none here) would not change that.
    assert _plan("What does relate-auth say?", b).anchors == ["Doc:notes"]
    # The title holds the whole key: the title is what the question wrote out.
    assert _plan("Who wrote ship surfaces/relate-auth soon?", b).anchors == ["Doc:plan"]


# A quoted value of the asked kind -------------------------------------------------------------------------


def test_a_quoted_line_before_the_label_filters_the_asked_kind() -> None:
    q = f'In which "relate" release did commit {SHA_A[:10]} ship?'
    p = _plan(q)
    assert p.anchors == [f"Commit:{SHA_A}"]  # not the README, whose title is "Relate"
    assert p.kind_values == ["relate"]
    assert "relate" in p.values
    assert p.kinds == ["Release"]
    b = _ask(q)
    assert "Release:v1.0.0" in b.nodes
    assert "Release:go/v1.0.0" not in b.nodes
    assert 'Only the Release items with "relate" are listed; 1 other linked here is not.' in b.text


def test_a_quoted_value_beside_a_field_name_filters_on_that_field() -> None:
    q = f'Which releases of the "relate" line include commit {SHA_A[:10]}?'
    assert _plan(q).kind_values == ["relate"]
    b = _ask(q)
    assert "Release:v1.0.0" in b.nodes
    assert "Release:go/v1.0.0" not in b.nodes
    # Without the scope's field names only a label word beside the quote is read that way.
    assert _plan(q, _briefer(field_names={})).kind_values == []
    # Beside a field that does not hold it, the value is not that field's.
    assert _plan(f'Which releases of the "relate" version include commit {SHA_A[:10]}?').kind_values == []


def test_a_value_no_end_holds_is_said_and_filters_nothing() -> None:
    b = _ask(f'In which "relate" release did commit {SHA_B[:8]} ship?')
    assert 'None of the Release items linked here has "relate".' in b.text
    assert "Release:go/v1.0.0" in b.nodes


def test_a_count_of_the_asked_kind_uses_the_value() -> None:
    b = _ask(f'How many "relate" releases include commit {SHA_A[:10]}?')
    assert b.shape == "count"
    assert 'Count: 1 Release with "relate"' in b.text
    assert "Doc:README.md" not in b.nodes


def test_a_quote_that_names_an_item_of_the_asked_kind_stays_an_anchor() -> None:
    p = _plan('Which doc is "Relate"?')
    assert p.kinds == ["Doc"]
    assert p.anchors == ["Doc:README.md"]
    assert p.kind_values == []


def test_a_quote_not_beside_the_asked_kind_reads_no_fields() -> None:
    fields = Fields()
    p = _plan(f'Is "Relate" about commit {SHA_A[:10]} or a release?', fields=fields)
    assert p.kind_values == []
    assert "Doc:README.md" in p.anchors
    assert fields.asked == []  # nothing beside the quote is the asked kind or one of its fields


def test_a_quoted_value_no_member_holds_stays_what_it_was() -> None:
    # "Zetaflow" (a title) is beside "release", but no release of the region has it as a field value.
    b = _briefer(gists={**GISTS, "Doc:README.md": "Zetaflow"})
    p = _plan(f'In which "zetaflow" release did commit {SHA_A[:10]} ship?', b)
    assert p.kind_values == []
    assert "Doc:README.md" in p.anchors


def test_the_fence_a_value_only_a_hidden_release_holds_is_never_found() -> None:
    # The region leaves out v1.0.0 (line "relate"); the store's v0.9.0 has that line too, but is no
    # member. The value is read on members only, so "relate" stays the README's title, and the brief
    # neither names a hidden release nor counts one among the others.
    links = [x for x in LINKS if x[0] != "Release:v1.0.0"]
    gists = {i: t for i, t in GISTS.items() if i != "Release:v1.0.0"}
    b = _briefer(gists=gists, links=links)
    fields = Fields()
    q = f'In which "relate" release did commit {SHA_A[:10]} ship?'
    p = _plan(q, b, fields=fields)
    assert p.kind_values == []
    assert set(fields.asked) <= set(b.graph.ids)
    assert "Release:v0.9.0" not in fields.asked
    seen = Fields()
    brief = _ask(q, b, seen)
    assert not {"Release:v1.0.0", "Release:v0.9.0"} & set(brief.nodes)
    assert "v1.0.0" not in brief.text
    assert "v0.9.0" not in brief.text
    assert set(seen.asked) <= set(b.graph.ids)


def test_the_fence_the_left_out_count_covers_members_only() -> None:
    # With v1.0.0 a member and v0.9.0 not, "1 other" is go/v1.0.0: the hidden release is never counted.
    b = _ask(f'In which "relate" release did commit {SHA_A[:10]} ship?')
    assert "1 other linked here is not" in b.text
    assert "v0.9.0" not in b.text


# The real relate world, in our own words ------------------------------------------------------------------
# Each question is a paraphrase of an old one (different words, the same meaning). Its gold comes from that
# question in the old question files: every fact (one of its forms) must be a word of the brief, and for a
# question whose answer the contributor may not see (hidden, none) the item it names must be shown. No brief
# may show an item the contributor may not see.

QUESTIONS = relate_briefs.ROOT / "bench" / "relate-repo"
PARAPHRASES = [
    # commit-author, "Who is the author of commit 4ff04f1db0?": a short hash names its commit.
    ("questions-test.toml", "gen-test-05", "Who wrote commit 4ff04f1db0?"),
    ("questions-test.toml", "gen-test-05", "Which person authored commit 4ff04f1db0?"),
    ("questions-test.toml", "gen-test-05", "Tell me the author of the change 4ff04f1db0."),
    # none-release, "Which release shipped commit b9e5174266?": the commit is named, and no release is.
    ("questions-test.toml", "gen-test-03", "What release includes b9e5174266?"),
    ("questions-test.toml", "gen-test-03", "Which release was commit b9e5174266 shipped in?"),
    ("questions-test.toml", "gen-test-03", "Has b9e5174266 gone out in any release?"),
    # commit-release, 'In which "relate" release did commit b563e1e0d2 ship?': a short hash, and a quoted
    # line beside the asked kind's label or beside one of its fields.
    ("questions-test.toml", "gen-test-57", 'Which "relate" release contains commit b563e1e0d2?'),
    ("questions-test.toml", "gen-test-57", 'Which release of the "relate" line did b563e1e0d2 go out in?'),
    ("questions-test.toml", "gen-test-57", 'Name the release of the line "relate" that includes b563e1e0d2.'),
    # module-files, "Which files does the module surfaces/relate-auth hold?": a title inside the key.
    ("questions-test.toml", "gen-test-26", "What files are in the module surfaces/relate-auth?"),
    ("questions-test.toml", "gen-test-26", "List the files inside surfaces/relate-auth."),
    ("questions-test.toml", "gen-test-26", "surfaces/relate-auth holds which files?"),
    # hidden-affects, "Which reports name the module extensions/relate-fs-to-graph as affected?"
    ("questions-test.toml", "gen-test-02", "What affects extensions/relate-fs-to-graph?"),
    (
        "questions-test.toml",
        "gen-test-02",
        "Is anything recorded against the module extensions/relate-fs-to-graph?",
    ),
    ("questions-test.toml", "gen-test-02", "Which advisories concern extensions/relate-fs-to-graph?"),
    # boundary-shipped-in, 'Which "relate" releases include a commit that touched the file
    # relate/relate-executor/src/exec/join/varlen.rs?': a title inside the key, and a quoted line.
    (
        "questions-dev.toml",
        "gen-dev-04",
        'Which "relate" releases include commits touching relate/relate-executor/src/exec/join/varlen.rs?',
    ),
    (
        "questions-dev.toml",
        "gen-dev-04",
        'Which release of the "relate" line includes a commit touching '
        "relate/relate-executor/src/exec/join/varlen.rs?",
    ),
    (
        "questions-dev.toml",
        "gen-dev-04",
        'Which releases of the line "relate" include a commit that touches '
        "relate/relate-executor/src/exec/join/varlen.rs?",
    ),
]


@cache
def _gold(file: str, qid: str) -> dict[str, Any]:
    rows = tomllib.loads((QUESTIONS / file).read_text(encoding="utf-8"))["question"]
    return dict(next(q for q in rows if q["id"] == qid))


def _words(text: str) -> set[str]:
    return {w.strip(".,:;()'\"") for w in text.split()}


@pytest.mark.parametrize(("file", "qid", "question"), PARAPHRASES)
def test_the_relate_world_brief_carries_the_answer(file: str, qid: str, question: str) -> None:
    relate_briefs.need_store()
    gold = _gold(file, qid)
    text, shown = relate_briefs.brief(question)
    if gold["kind"] in ("fact", "boundary"):
        words = _words(text)
        assert gold["facts"], qid
        assert [f for f in gold["facts"] if not words & set(f)] == [], text
    else:
        assert gold["params"]["anchor"] in shown, text
    assert not shown & relate_briefs.private_ids()


def test_the_relate_world_line_filter_leaves_out_the_other_lines() -> None:
    relate_briefs.need_store()
    text, shown = relate_briefs.brief('Which "relate" release contains commit b563e1e0d2?')
    assert "README.md" not in text
    assert 'Only the Release items with "relate" are listed' in text
    assert [i for i in shown if i.startswith("Release:") and "/" in i.partition(":")[2]] == []
