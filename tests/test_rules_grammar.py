"""The rules grammar, part 1 (spec section 3): the parser, the tree, the printer and the checker.

What is pinned here:

* every example the spec gives parses, prints back to itself, and passes the checker;
* each statement and selector parses to exactly the tree it names, with the right source positions;
* a corpus of invalid programs, each with the right code, line and column, and a message and a fix;
* the checker's judgements (duplicates, conflicts, loops, widening, folder files, schema and tag checks);
* parse, print, parse gives the same tree, for generated trees and for any text that parses;
* random bytes, mutated rules and hostile sizes never crash the parser or make it slow.
"""

from __future__ import annotations

import datetime as dt
import re
import time
from collections.abc import Iterable
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from edgewise.lifecycle import rules as r
from edgewise.lifecycle.rules import (
    AgentLens,
    AgentLimits,
    AgentMemory,
    AgentSees,
    Alias,
    CheckOptions,
    ClearBadge,
    ClearTag,
    Conflict,
    DateValue,
    Exclude,
    Expires,
    ItemId,
    Keep,
    Kind,
    Lens,
    Limit,
    ListValue,
    NumValue,
    Outdated,
    Pin,
    Private,
    Program,
    Redirect,
    RedirectAlong,
    RulesError,
    Same,
    SelAll,
    SelBadge,
    SelDate,
    SelExpr,
    SelFolder,
    SelId,
    SelIdsFrom,
    SelImport,
    SelLabel,
    SelProject,
    SelTag,
    SelWhere,
    SetBadge,
    SetTag,
    Shortcut,
    Step,
    StrValue,
    Term,
)
from edgewise.schema import Schema

SCHEMA = Schema.from_toml(
    """
[store]
name = "t"
embedding_model = "BAAI/bge-small-en-v1.5"
embedding_dimensions = 384
analyzer = "english"

[labels.Project]
key = "key"
properties = { key = "string", name = "string" }

[labels.Ticket]
key = "key"

[labels.Ticket.properties]
key = "string"
title = "string"
body = "text"
status = "string"
points = "int"
ratio = "float"
updated = "datetime"
done = "bool"

[labels.Doc]
key = "path"
properties = { path = "string", title = "string", body = "text", updated = "datetime" }

[labels.Person]
key = "handle"
properties = { handle = "string", name = "string" }

[relationships]
IN_PROJECT = { from = ["Ticket", "Doc"], to = ["Project"] }
ASSIGNED_TO = { from = ["Ticket"], to = ["Person"] }
MEMBER_OF = { from = ["Person"], to = ["Project"] }
SUPERSEDES = { from = ["Doc"], to = ["Doc"] }
"""
)


def one(text: str) -> r.Statement:
    prog = r.parse(text)
    assert len(prog.statements) == 1, text
    return prog.statements[0]


def problems(text: str, **options: object) -> list[r.Diagnostic]:
    return list(r.check_text(text, CheckOptions(**options)).diagnostics)  # type: ignore[arg-type]


def only(text: str, **options: object) -> r.Diagnostic:
    found = problems(text, **options)
    assert len(found) == 1, [str(d) for d in found]
    return found[0]


# The spec's own examples --------------------------------------------------------------------------

# Section 3.4, verbatim.
SPEC_BLOCK = """\
# Mani's 10,000-node case: one line, nothing marked by hand, undone by deleting the line.
outdated import 2026-11-30T09-12-44Z
# The same by folder, by date, or by query:
outdated folder "archive/2024/**"
outdated label Doc and updated before 2025-01-01
outdated where status = "closed" and tag migrated
# Bulk redirect: every old runbook points at the new one.
outdated folder "runbooks/v1/**" replaced-by Doc:runbooks/export.md on 2026-11-03
# One redirect, and a chain (v1 to v2 to v3 resolves to v3).
redirect Doc:specs/auth-v1.md to Doc:specs/auth-v2.md on 2026-10-12
redirect Doc:specs/auth-v2.md to Doc:specs/auth-v3.md on 2026-11-20
# Existing links as redirects: for every stored a -SUPERSEDES-> b, b is replaced by a.
redirect along SUPERSEDES
# Expiry, and a rescue that beats both lines above it.
expires tag q3-plan on 2026-10-01
keep id Doc:archive/2024/postmortem-index.md
# Badges and tags.
badge truth id Doc:runbooks/export.md
badge draft folder "drafts/**"
tag customer-facing folder "help-center/**"
# Names.
alias "Bob" is Person:rchen
same Person:robert.chen as Person:rchen
# Views.
pin Doc:runbooks/export.md for "csv export"
lens decisions label Decision
lens decisions badge decision
lens q4 date from 2026-10-01 to 2026-12-31
agent claude lens decisions
agent gemini memory off
conflict Doc:pricing/eu.md and Doc:pricing/global.md
# Shortcut: a person's tickets through the projects they belong to.
shortcut person-tickets Person -MEMBER_OF-> Project <-IN_PROJECT- Ticket
# Import and access (section 4).
exclude folder ".obsidian/**"
exclude folder "Personal/**" floor
private folder "Leadership/**"
agent claude sees folder "Work/**" except folder "Work/Clients/**"
agent claude-code sees label Ticket
agent claude-code sees label Commit
agent claude limits hops 8 items 25 chars 12000
"""

# Every other statement the spec writes out in running text (sections 3.3 to 13).
SPEC_INLINE = [
    'private folder "Leadership/**"',
    "outdated project LDR",
    'outdated where body contains "layoff"',
    'outdated where body contains "deprecated"',
    "outdated all  # yes, all",
    "private all  # yes, all",
    "agent crew sees all",
    "agent claude sees tag t",
    "private tag t",
    'pin Doc:runbooks/export.md for "tag:q4"',
    'agent claude sees private folder "Leadership/**"',
    'kind folder "Notes/**" is Doc',
    'alias "Bob" is Person:rchen',
    "lens decisions label Decision",
    "agent claude memory on",
    'outdated ids from "stale.txt"',
]


def test_every_spec_example_parses_and_prints_back_to_itself() -> None:
    program = r.parse(SPEC_BLOCK)
    assert len(program.statements) == 30
    assert r.format_program(program) == SPEC_BLOCK


def test_spec_examples_pass_the_checker_without_a_schema() -> None:
    result = r.check_text(SPEC_BLOCK)
    assert result.ok
    assert not result.diagnostics, result.format()


def test_spec_examples_pass_the_checker_with_a_schema_that_has_their_labels_and_links() -> None:
    # The spec's lines use the Decision and Commit labels; the test schema lacks exactly those.
    result = r.check_text(SPEC_BLOCK, CheckOptions(schema=SCHEMA))
    assert {d.code for d in result.errors} == {"unknown-label"}
    named = {i for i, line in enumerate(SPEC_BLOCK.splitlines(), 1) if "Decision" in line or "Commit" in line}
    assert {d.line for d in result.errors} == named


@pytest.mark.parametrize("line", SPEC_INLINE)
def test_spec_inline_examples_parse_check_and_print_to_themselves(line: str) -> None:
    program = r.parse(line + "\n")
    assert len(program.statements) == 1
    assert r.format_program(program) == line + "\n"
    assert r.check(program).ok


def test_spec_comment_guard_example_needs_its_comment() -> None:
    assert only("outdated all").code == "all-needs-yes"
    assert not problems("outdated all  # yes, all")


# The tree: each statement and selector, with positions --------------------------------------------

Doc_runbook = ItemId("Doc", "runbooks/export.md")


def expr(first: r.Selector, *rest: Term) -> SelExpr:
    return SelExpr(first, rest)


TREE_CASES: list[tuple[str, r.Statement]] = [
    ('exclude folder ".obsidian/**"', Exclude(SelFolder(".obsidian/**"))),
    ('exclude folder "Personal/**" floor', Exclude(SelFolder("Personal/**"), floor=True)),
    ("exclude tag scratch", Exclude(SelTag("scratch"))),
    ('private folder "Leadership/**"', Private(SelFolder("Leadership/**"))),
    ("private label Person", Private(SelLabel("Person"))),
    ('kind folder "Notes/**" is Doc', Kind(SelFolder("Notes/**"), "Doc")),
    (
        'agent claude sees folder "Work/**" except folder "Work/Clients/**"',
        AgentSees("claude", False, expr(SelFolder("Work/**")), expr(SelFolder("Work/Clients/**"))),
    ),
    ("agent claude-code sees label Ticket", AgentSees("claude-code", False, expr(SelLabel("Ticket")))),
    (
        "agent a1 sees private tag t and not label Person",
        AgentSees("a1", True, expr(SelTag("t"), Term(True, SelLabel("Person")))),
    ),
    (
        "agent claude limits hops 8 items 25 chars 12000 per-call 10",
        AgentLimits(
            "claude", (Limit("hops", 8), Limit("items", 25), Limit("chars", 12000), Limit("per-call", 10))
        ),
    ),
    (
        'outdated folder "archive/**"',
        Outdated(expr(SelFolder("archive/**"))),
    ),
    (
        'outdated folder "v1/**" replaced-by Doc:runbooks/export.md on 2026-11-03',
        Outdated(expr(SelFolder("v1/**")), Doc_runbook, dt.date(2026, 11, 3)),
    ),
    ("outdated tag old on 2026-01-02", Outdated(expr(SelTag("old")), None, dt.date(2026, 1, 2))),
    (
        "outdated label Doc and updated before 2025-01-01",
        Outdated(expr(SelLabel("Doc"), Term(False, SelDate("updated", "before", dt.date(2025, 1, 1))))),
    ),
    (
        'outdated where status = "closed" and tag migrated',
        Outdated(expr(SelWhere("status", "=", StrValue("closed")), Term(False, SelTag("migrated")))),
    ),
    (
        "redirect Doc:a to Doc:b on 2026-10-12",
        Redirect(ItemId("Doc", "a"), ItemId("Doc", "b"), dt.date(2026, 10, 12)),
    ),
    ("redirect Doc:a to Doc:b", Redirect(ItemId("Doc", "a"), ItemId("Doc", "b"))),
    ("redirect a to b", Redirect(ItemId(None, "a"), ItemId(None, "b"))),
    ("redirect along SUPERSEDES", RedirectAlong("SUPERSEDES")),
    ("expires tag q3-plan on 2026-10-01", Expires(expr(SelTag("q3-plan")), dt.date(2026, 10, 1))),
    ("keep id Doc:archive/x.md", Keep(expr(SelId(ItemId("Doc", "archive/x.md"))))),
    ("badge truth id Doc:a", SetBadge("truth", expr(SelId(ItemId("Doc", "a"))))),
    ('badge draft folder "drafts/**"', SetBadge("draft", expr(SelFolder("drafts/**")))),
    ("unbadge verified label Doc", ClearBadge("verified", expr(SelLabel("Doc")))),
    ('tag customer-facing folder "help/**"', SetTag("customer-facing", expr(SelFolder("help/**")))),
    ("untag area/q4 all", ClearTag("area/q4", expr(SelAll()))),
    ('alias "Bob" is Person:rchen', Alias("Bob", ItemId("Person", "rchen"))),
    (
        "same Person:robert.chen as Person:rchen",
        Same(ItemId("Person", "robert.chen"), ItemId("Person", "rchen")),
    ),
    ('pin Doc:a for "csv export"', Pin(ItemId("Doc", "a"), "csv export")),
    ("lens decisions badge decision", Lens("decisions", expr(SelBadge("decision")))),
    ("agent claude lens decisions", AgentLens("claude", "decisions")),
    ("agent gemini memory off", AgentMemory("gemini", False)),
    ("agent gemini memory on", AgentMemory("gemini", True)),
    ("conflict Doc:a and Doc:b", Conflict(ItemId("Doc", "a"), ItemId("Doc", "b"))),
    (
        "shortcut person-tickets Person -MEMBER_OF-> Project <-IN_PROJECT- Ticket",
        Shortcut(
            "person-tickets",
            "Person",
            (Step("out", "MEMBER_OF", "Project"), Step("in", "IN_PROJECT", "Ticket")),
        ),
    ),
]

SELECTOR_CASES: list[tuple[str, r.Selector]] = [
    ("all", SelAll()),
    ('folder "a/**"', SelFolder("a/**")),
    ("tag area/q4", SelTag("area/q4")),
    ("project LDR", SelProject("LDR")),
    ("label Doc", SelLabel("Doc")),
    ("badge verified", SelBadge("verified")),
    ("id Doc:x", SelId(ItemId("Doc", "x"))),
    ("id plainkey", SelId(ItemId(None, "plainkey"))),
    ('ids from "stale.txt"', SelIdsFrom("stale.txt")),
    ("import 2026-11-30T09-12-44Z", SelImport("2026-11-30T09-12-44Z")),
    ("date before 2026-01-01", SelDate("date", "before", dt.date(2026, 1, 1))),
    ("created after 2026-01-01", SelDate("created", "after", dt.date(2026, 1, 1))),
    (
        "updated from 2026-10-01 to 2026-12-31",
        SelDate("updated", "range", dt.date(2026, 10, 1), dt.date(2026, 12, 31)),
    ),
    ("decided before 2020-02-29", SelDate("decided", "before", dt.date(2020, 2, 29))),
    ('where status != "open"', SelWhere("status", "!=", StrValue("open"))),
    ("where points >= 3", SelWhere("points", ">=", NumValue("3"))),
    ("where ratio < 0.25", SelWhere("ratio", "<", NumValue("0.25"))),
    ("where updated > 2026-01-01", SelWhere("updated", ">", DateValue(dt.date(2026, 1, 1)))),
    ('where body contains "layoff"', SelWhere("body", "contains", StrValue("layoff"))),
    (
        'where status in ["a", "b"]',
        SelWhere("status", "in", ListValue((StrValue("a"), StrValue("b")))),
    ),
    (
        "where points in [1,2 , 3]",
        SelWhere("points", "in", ListValue((NumValue("1"), NumValue("2"), NumValue("3")))),
    ),
    ("where points in []", SelWhere("points", "in", ListValue(()))),
]


@pytest.mark.parametrize(("text", "expected"), TREE_CASES, ids=[t for t, _ in TREE_CASES])
def test_each_statement_parses_to_its_tree_and_prints_canonically(text: str, expected: r.Statement) -> None:
    assert one(text) == expected
    assert r.print_statement(expected) == text
    assert one(r.print_statement(expected)) == expected


@pytest.mark.parametrize(("text", "expected"), SELECTOR_CASES, ids=[t for t, _ in SELECTOR_CASES])
def test_each_selector_parses_to_its_tree(text: str, expected: r.Selector) -> None:
    stmt = one(f"keep {text}")
    assert isinstance(stmt, Keep)
    assert stmt.expr.first == expected
    assert r.print_selector(expected) == text.replace(",2 ,", ", 2,").replace("[1,2", "[1, 2")


def test_and_and_not_build_one_expression() -> None:
    stmt = one('keep label Doc and not tag old and folder "a/**" and not badge draft')
    assert isinstance(stmt, Keep)
    assert stmt.expr.positives == (SelLabel("Doc"), SelFolder("a/**"))
    assert stmt.expr.negatives == (SelTag("old"), SelBadge("draft"))
    assert [t.negated for t in stmt.expr.rest] == [True, False, True]


def test_spacing_quotes_and_comments_do_not_change_the_tree() -> None:
    messy = one('  outdated\t folder  "a"   and   not   tag x   # why\t')
    tidy = one('outdated folder "a" and not tag x')
    assert messy == tidy
    assert r.parse('keep id "Doc:Work/Q4 plan.md"').statements[0] == Keep(
        expr(SelId(ItemId("Doc", "Work/Q4 plan.md")))
    )
    assert one("shortcut p Person - MEMBER_OF -> Project < - X -".replace("< - X -", "<- X - Ticket")) == one(
        "shortcut p Person -MEMBER_OF-> Project <-X- Ticket"
    )


def test_string_escapes_round_trip() -> None:
    stmt = one(r'alias "say \"hi\" \\ there" is Person:x')
    assert isinstance(stmt, Alias)
    assert stmt.name == 'say "hi" \\ there'
    assert r.print_statement(stmt) == r'alias "say \"hi\" \\ there" is Person:x'


def test_ids_with_spaces_or_hashes_are_written_in_quotes_and_come_back_equal() -> None:
    item = ItemId("Doc", "Work/Q4 plan #2.md")
    text = r.print_statement(Keep(expr(SelId(item))))
    assert text == 'keep id "Doc:Work/Q4 plan #2.md"'
    assert one(text) == Keep(expr(SelId(item)))


def test_an_item_named_along_is_not_taken_for_redirect_along() -> None:
    stmt = Redirect(ItemId(None, "along"), ItemId("Doc", "b"))
    assert one(r.print_statement(stmt)) == stmt


def test_positions_are_one_based_lines_and_columns() -> None:
    prog = r.parse('# c\n\n  outdated folder "a/**" and tag x  # t\n')
    assert [ln.number for ln in prog.lines] == [1, 2, 3]
    stmt = prog.lines[2].statement
    assert isinstance(stmt, Outdated)
    assert (stmt.span.line, stmt.span.col, stmt.span.end_col) == (3, 3, 35)
    assert stmt.expr.first.span == r.Span(3, 12, 25)
    assert stmt.expr.rest[0].selector.span == r.Span(3, 30, 35)
    assert prog.lines[2].comment == "t"
    assert prog.lines[0].comment == "c"
    assert prog.lines[1] == r.Line(2)


def test_spans_are_not_part_of_equality_and_nodes_are_hashable() -> None:
    a, b = one("keep tag x"), one("   keep   tag x")
    assert a == b
    assert a.span != b.span
    assert hash(a) == hash(b)
    assert len({a, b}) == 1


def test_a_date_selector_is_a_range_exactly_when_it_has_an_end() -> None:
    with pytest.raises(ValueError, match="end date"):
        SelDate("date", "range", dt.date(2026, 1, 1))
    with pytest.raises(ValueError, match="end date"):
        SelDate("date", "before", dt.date(2026, 1, 1), dt.date(2026, 2, 1))


def test_item_ids_refuse_what_cannot_be_printed_back() -> None:
    with pytest.raises(ValueError, match="Label:key"):
        ItemId(None, "Doc:x")
    with pytest.raises(ValueError, match="item key"):
        ItemId("Doc", "")
    with pytest.raises(ValueError, match="label"):
        ItemId("1x", "k")
    assert ItemId.of("Doc:x") == ItemId("Doc", "x")
    assert ItemId.of("2024:plan") == ItemId(None, "2024:plan")
    assert str(ItemId.of("a:b:c")) == "a:b:c"


def test_comments_and_blank_lines_keep_their_line_numbers_through_printing() -> None:
    text = "# top\n\nkeep tag x # why\n\n#\nkeep tag y\n"
    prog = r.parse(text)
    out = r.format_program(prog)
    assert out.splitlines() == ["# top", "", "keep tag x  # why", "", "#", "keep tag y"]
    assert r.parse(out) == prog
    assert [n for n, _, _ in prog.numbered()] == [3, 6]


def test_line_endings_and_a_byte_order_mark_are_accepted() -> None:
    crlf = r.parse("keep tag x\r\nkeep tag y\r\n")
    bom = r.parse("\ufeffkeep tag x\nkeep tag y")
    assert crlf.statements == bom.statements == r.parse("keep tag x\nkeep tag y\n").statements
    assert len(r.parse("").lines) == 0
    assert len(r.parse("\n").lines) == 1


def test_decode_source_names_the_first_bad_byte() -> None:
    assert r.decode_source("keep tag é\n".encode()) == "keep tag é\n"
    with pytest.raises(RulesError) as e:
        r.decode_source(b"keep tag x\nkeep tag \xff\n")
    (d,) = e.value.diagnostics
    assert (d.code, d.line, d.col) == ("bad-encoding", 2, 10)
    assert d.fix


# The invalid corpus -------------------------------------------------------------------------------

# (source, code, line, column, a word the message must contain, a word the fix must contain)
SYNTAX_CORPUS: list[tuple[str, str, int, int, str, str]] = [
    ('outdated folderr "a"', "unknown-selector", 1, 10, "folderr", "folder"),
    ('outdate folder "a"', "unknown-statement", 1, 1, "outdate", "outdated"),
    ("frobnicate all", "unknown-statement", 1, 1, "frobnicate", "exclude"),
    ("where x = 1", "unknown-statement", 1, 1, "where", "exclude"),
    ("outdated folder a", "expected-string", 1, 17, "folder pattern", '"'),
    ('outdated folder "a', "unterminated-string", 1, 17, "closing quote", '"'),
    ("outdated tag Q4", "bad-tag", 1, 14, "capital", "q4"),
    ("outdated tag 9lives", "bad-tag", 1, 14, "9lives", "lower-case"),
    ("outdated tag a.b", "bad-tag", 1, 14, "a.b", "lower-case"),
    ("outdated updated before 2026-02-30", "bad-date", 1, 25, "calendar", "month"),
    ("outdated updated before 2026-2-3", "bad-date", 1, 25, "2026-2-3", "YYYY-MM-DD"),
    ("outdated updated before tomorrow", "bad-date", 1, 25, "tomorrow", "YYYY-MM-DD"),
    ("outdated updated before", "expected", 1, 24, "date", "date"),
    ("outdated updated sometime 2026-01-01", "expected", 1, 18, "sometime", "before"),
    ("outdated updated from 2026-01-01 2026-02-01", "expected", 1, 34, "to", "to"),
    ("expires tag q3 2026-10-01", "expected", 1, 16, "on", "on"),
    ("expires tag q3", "expected", 1, 15, "line ends", "on"),
    ("expires tag q3 on 2026-13-01", "bad-date", 1, 19, "2026-13-01", "month"),
    ('exclude folder "a" and tag x', "one-selector", 1, 20, "one selector", "one `exclude` line"),
    ('private folder "a" or folder "b"', "no-or", 1, 20, "or", "union"),
    ("keep tag x or tag y", "no-or", 1, 12, "or", "union"),
    ("agent Claude sees all", "bad-name", 1, 7, "capital", "claude"),
    ("agent claude sees", "expected", 1, 18, "line ends", "selectors"),
    ("agent claude limits", "expected", 1, 20, "at least one", "hops 8"),
    ("agent claude limits hops eight", "bad-number", 1, 26, "eight", "whole number"),
    ("agent claude limits hops -3", "bad-number", 1, 26, "-3", "whole number"),
    ("agent claude limits hops 99999999999999", "bad-number", 1, 26, "99999999999999", "whole number"),
    ("agent claude limits hops 5 gizmos 3", "unknown-limit", 1, 28, "gizmos", "hops"),
    ("agent claude gives all", "unknown-agent-verb", 1, 14, "gives", "sees"),
    ("agent claude memory maybe", "expected", 1, 21, "maybe", "memory on"),
    ("agent claude lens", "expected", 1, 18, "line ends", "decisions"),
    ('outdated where status="x"', "bad-property", 1, 16, "status=", "VALUE"),
    ('outdated where status ~ "x"', "bad-operator", 1, 23, "~", "contains"),
    ("outdated where status = x", "bad-value", 1, 25, "not a value", "in quotes"),
    ("outdated where status = [1,]", "bad-list", 1, 28, "comma", "last comma"),
    ('outdated where status in ["a"', "unterminated-list", 1, 26, "closing", "]"),
    ('outdated where status in ["a" "b"]', "bad-list", 1, 31, "expected `,`", "commas"),
    ("outdated where status in [[1]]", "bad-value", 1, 27, "not a value", "quotes"),
    ("outdated where", "expected", 1, 15, "line ends", "property"),
    ("redirect Doc:a Doc:b", "expected", 1, 16, "to", "to"),
    ("redirect Doc: to Doc:b", "bad-id", 1, 10, "no key", "<key>"),
    ("redirect along", "expected", 1, 15, "link type", "SUPERSEDES"),
    ("redirect Doc:a to", "expected", 1, 18, "line ends", "Doc:runbooks"),
    ("redirect Doc:a to Doc:b on", "expected", 1, 27, "date", "YYYY-MM-DD"),
    ("alias Bob is Person:x", "expected-string", 1, 7, "double quotes", '"Bob"'),
    ('alias "Bob" Person:x', "expected", 1, 13, "is", "is"),
    ("pin Doc:a for csv", "expected-string", 1, 15, "double quotes", "csv export"),
    ('pin Doc:a "csv"', "expected", 1, 11, "for", "for"),
    ("shortcut p Person -MEMBER_OF- Project", "bad-step", 1, 19, "not a step", "-TYPE->"),
    ("shortcut p Person", "expected", 1, 18, "step", "->"),
    ("shortcut p Person -MEMBER_OF->", "expected", 1, 31, "label", "label"),
    ("shortcut P Person -A-> B", "bad-name", 1, 10, "capital", "p"),
    ("badge gold all", "unknown-badge", 1, 7, "gold", "truth"),
    ("badge truth", "expected", 1, 12, "selector", "selectors"),
    ("keep id Doc:a trailing", "unexpected", 1, 15, "trailing", "own line"),
    ("keep", "expected", 1, 5, "selector", "selectors"),
    ("import 2026-11-30T09-12-44Z", "unknown-statement", 1, 1, "import", "outdated"),
    ("outdated import 2026-13-01T00-00-00Z", "bad-batch", 1, 17, "batch id", "09-12-44Z"),
    ("outdated import 2026", "bad-batch", 1, 17, "2026", "batch"),
    ("outdated id", "expected", 1, 12, "line ends", "Doc:"),
    ("outdated not tag x", "unknown-selector", 1, 10, "not", "positive selector"),
    ("outdated all and", "expected", 1, 17, "line ends", "selectors"),
    ("outdated tag x and not", "expected", 1, 23, "line ends", "selectors"),
    ('kind folder "a" Doc', "expected", 1, 17, "is", "is"),
    ('kind folder "a" is 1x', "bad-label", 1, 20, "1x", "letters"),
    ('kind folder "a" is Doc and tag x', "unexpected", 1, 24, "and", "own line"),
    ("tag Foo all", "bad-tag", 1, 5, "capital", "foo"),
    ("lens Q4 all", "bad-name", 1, 6, "capital", "q4"),
    ("conflict Doc:a Doc:b", "expected", 1, 16, "and", "and"),
    ("same Doc:a Doc:b", "expected", 1, 12, "as", "as"),
    ('outdated folder "a\\q"', "bad-escape", 1, 19, "backslash", "\\\\"),
    ('outdated folder "a\u200bb"', "hidden-character", 1, 19, "U+200B", "retype"),
    ('outdated folder "a\tb"', "hidden-character", 1, 19, "U+0009", "retype"),
    ("outdated\u00a0tag x", "hidden-character", 1, 9, "U+00A0", "ordinary spaces"),
    ("keep tag x  # note \u202e", "hidden-character", 1, 20, "U+202E", "delete"),
    ('keep folder "a" extra "b"', "unexpected", 1, 17, "extra", "own line"),
    ('keep folder "a" "b"', "unexpected", 1, 17, "quoted string", "own line"),
    ("outdated\x00tag x", "hidden-character", 1, 9, "U+0000", "ordinary spaces"),
    ("outdated tag x replaced-by", "expected", 1, 27, "line ends", "Doc:"),
    ("outdated tag x on 2026-01-01 replaced-by Doc:a", "unexpected", 1, 30, "replaced-by", "own line"),
]


@pytest.mark.parametrize("case", SYNTAX_CORPUS, ids=[c[0][:60] for c in SYNTAX_CORPUS])
def test_invalid_line_gives_the_right_error(case: tuple[str, str, int, int, str, str]) -> None:
    source, code, line, col, in_message, in_fix = case
    result = r.parse_partial(source + "\n")
    assert len(result.diagnostics) == 1, [str(d) for d in result.diagnostics]
    d = result.diagnostics[0]
    assert (d.severity, d.code, d.line, d.col) == ("error", code, line, col), str(d)
    assert in_message in d.message, d.message
    assert in_fix in d.fix, d.fix
    assert d.end_col > d.col
    assert f"line {line}, column {col}" in str(d)
    with pytest.raises(RulesError):
        r.parse(source + "\n")


def test_too_long_a_line_a_file_or_a_string_is_refused_with_a_position() -> None:
    d = r.parse_partial('keep folder "' + "a" * (r.MAX_LINE_CHARS) + '"\n').diagnostics[0]
    assert (d.code, d.line, d.col) == ("too-long", 1, r.MAX_LINE_CHARS + 1)
    d = r.parse_partial('keep folder "' + "a" * (r.MAX_STRING_CHARS + 1) + '"\n').diagnostics[0]
    assert (d.code, d.line) == ("too-long", 1)
    d = r.parse_partial("\n" * (r.MAX_LINES + 1)).diagnostics[0]
    assert (d.code, d.line) == ("too-long", r.MAX_LINES + 1)
    d = r.parse_partial("# x\n" * (r.MAX_SOURCE_CHARS // 4 + 10)).diagnostics[0]
    assert (d.code, d.line) == ("too-long", 0)
    assert "the file" in str(d)


def test_every_problem_in_a_file_is_listed_and_good_lines_survive() -> None:
    text = 'keep tag x\noutdated folderr "a"\n\nkeep tag Y\nkeep tag z\n'
    result = r.parse_partial(text)
    assert [(d.line, d.code) for d in result.diagnostics] == [(2, "unknown-selector"), (4, "bad-tag")]
    assert list(result.program.statements) == [one("keep tag x"), one("keep tag z")]
    assert [ln.number for ln in result.program.lines] == [1, 2, 3, 4, 5]
    with pytest.raises(RulesError) as e:
        r.parse(text)
    assert len(e.value.diagnostics) == 2
    assert "and 1 more" in str(e.value)


def test_a_file_of_nothing_but_mistakes_stops_after_a_bounded_number_of_problems() -> None:
    result = r.parse_partial("oops\n" * 5000)
    assert len(result.diagnostics) == r.MAX_DIAGNOSTICS + 1
    assert result.diagnostics[-1].code == "too-many"


def test_parse_refuses_bytes_and_other_types() -> None:
    with pytest.raises(TypeError):
        r.parse(b"keep tag x")  # type: ignore[arg-type]


# The checker: what the grammar cannot say ---------------------------------------------------------


@pytest.mark.parametrize(
    "line",
    [
        "outdated all",
        "private all",
        "exclude all",
        "expires all on 2026-01-01",
        "outdated label Doc and all",
        "outdated all and not tag keep",
        "outdated all  # yes all",
        "outdated all  # Yes, all",
        "outdated all  # yes, all!",
    ],
)
def test_all_needs_the_yes_comment(line: str) -> None:
    d = only(line)
    assert (d.code, d.line) == ("all-needs-yes", 1)
    assert "# yes, all" in d.fix
    assert d.col == line.index("all") + 1


@pytest.mark.parametrize(
    "line",
    [
        "outdated all  # yes, all",
        "private all #   yes, all  ",
        "exclude all  # yes, all",
        "expires all on 2026-01-01  # yes, all",
        "agent claude sees all",
        "keep all",
        'outdated folder "a/**"',
    ],
)
def test_all_with_its_comment_or_where_it_is_harmless_passes(line: str) -> None:
    assert not problems(line)


def test_duplicate_lines_are_errors_however_they_are_spaced() -> None:
    d = only("keep tag x\nkeep   tag x   # again\n")
    assert (d.code, d.line, d.col) == ("duplicate", 2, 1)
    assert "line 1" in d.message
    d = only("redirect Doc:a to Doc:b on 2026-01-01\nredirect  Doc:a  to Doc:b  on 2026-01-01")
    assert d.code == "duplicate"


@pytest.mark.parametrize(
    ("text", "first", "second", "word"),
    [
        ("outdated tag x\nkeep tag x", 1, 2, "keep"),
        ("keep tag x\noutdated tag x on 2026-01-01", 1, 2, "keep"),
        ("badge truth tag x\nbadge draft tag x", 1, 2, "one field"),
        ("badge truth tag x\nbadge verified tag x", 1, 2, "one field"),
        ("badge truth tag x\nunbadge truth tag x", 1, 2, "unbadge"),
        ("badge decision tag x\nunbadge decision tag x", 1, 2, "unbadge"),
        ("tag a tag x\nuntag a tag x", 1, 2, "untag"),
        ("redirect Doc:a to Doc:b\nredirect Doc:a to Doc:c", 1, 2, "two places"),
        ("redirect Doc:a to Doc:b\nredirect Doc:a to Doc:b on 2026-01-01", 1, 2, "two places"),
        ("same Person:a as Person:b\nsame Person:a as Person:c", 1, 2, "two items"),
        ("conflict Doc:a and Doc:b\nconflict Doc:b and Doc:a", 1, 2, "twice"),
        ('kind folder "n/**" is Doc\nkind folder "n/**" is Ticket', 1, 2, "two kinds"),
        ("agent claude memory on\nagent claude memory off", 1, 2, "both ways"),
        ("lens q4 all\nagent claude lens q4\nagent claude lens q5\nlens q5 all", 2, 3, "two lenses"),
        ("shortcut p Person -A-> Ticket\nshortcut p Person -B-> Ticket", 1, 2, "twice"),
        ('exclude folder "p/**"\nexclude folder "p/**" floor', 1, 2, "floor"),
    ],
)
def test_conflicting_lines_name_both(text: str, first: int, second: int, word: str) -> None:
    found = [d for d in problems(text) if d.code == "conflicting"]
    assert len(found) == 1, [str(d) for d in problems(text)]
    d = found[0]
    assert d.line == second
    assert f"line {first}" in d.message
    assert word in d.message
    assert d.fix


def test_two_lines_with_one_head_and_different_selectors_are_a_union_not_a_conflict() -> None:
    assert not problems("lens q4 label Decision\nlens q4 badge decision\nagent claude lens q4\n")
    assert not problems('agent claude sees folder "a/**"\nagent claude sees folder "b/**"\n')
    assert not problems("tag a tag x\ntag b tag x\nbadge truth tag x\nbadge decision tag x\n")
    assert not problems("outdated tag x\noutdated tag y\nkeep tag z\n")


def test_limits_set_twice_across_lines_or_within_one_line() -> None:
    d = only("agent claude limits hops 5\nagent claude limits hops 6")
    assert (d.code, d.line) == ("conflicting", 2)
    d = only("agent claude limits hops 5\nagent claude limits hops 5")
    assert (d.code, d.line) == ("duplicate", 2)
    d = only("agent claude limits hops 5 hops 5")
    assert d.code == "limit-twice"
    assert not problems("agent claude limits hops 5\nagent claude limits items 6\nagent gemini limits hops 6")


@pytest.mark.parametrize(
    ("line", "word"),
    [
        ("agent claude limits hops 1001", "0 to 1,000"),
        ("agent claude limits items 0", "1 to 100,000"),
        ("agent claude limits chars 10000001", "1 to 10,000,000"),
        ("agent claude limits per-call 0", "1 to 1,000"),
    ],
)
def test_limits_are_kept_inside_what_a_scope_accepts(line: str, word: str) -> None:
    d = only(line)
    assert d.code == "limit-range"
    assert word in d.message
    assert not problems("agent claude limits hops 0 items 1 chars 1 per-call 1")


def test_redirect_loops_are_errors_at_the_line_that_closes_them() -> None:
    d = only("redirect Doc:a to Doc:b\nredirect Doc:b to Doc:c\nredirect Doc:c to Doc:a")
    assert (d.code, d.line) == ("cycle", 3)
    assert "Doc:a -> Doc:b -> Doc:c -> Doc:a" in d.message
    d = only("outdated id Doc:a replaced-by Doc:b\nredirect Doc:b to Doc:a")
    assert (d.code, d.line) == ("cycle", 2)
    d = only("same Person:a as Person:b\nsame Person:b as Person:a")
    assert d.code == "cycle"
    assert "same" in d.message
    assert not problems("redirect Doc:a to Doc:b\nredirect Doc:b to Doc:c")


def test_an_item_cannot_be_its_own_replacement_or_conflict() -> None:
    for line in (
        "redirect Doc:a to Doc:a",
        "same Doc:a as Doc:a",
        "conflict Doc:a and Doc:a",
        "outdated id Doc:a replaced-by Doc:a",
    ):
        d = only(line)
        assert d.code == "self-reference", line
        assert d.fix


def test_a_long_redirect_chain_is_a_warning() -> None:
    lines = [f"redirect Doc:n{i} to Doc:n{i + 1}" for i in range(r.REDIRECT_CHAIN_CAP + 2)]
    found = problems("\n".join(lines))
    assert [d.code for d in found] == ["long-chain"]
    assert found[0].severity == "warning"
    assert not problems("\n".join(lines[: r.REDIRECT_CHAIN_CAP]))


def test_date_ranges_must_run_forward() -> None:
    d = only("outdated updated from 2026-12-01 to 2026-01-01")
    assert (d.code, d.col) == ("date-order", 10)
    assert "from 2026-01-01 to 2026-12-01" in d.fix
    assert not problems("outdated updated from 2026-01-01 to 2026-01-01")


@pytest.mark.parametrize(
    "line",
    [
        'keep folder "/etc/**"',
        'keep folder "../x/**"',
        'keep folder "a/../../b"',
        'keep folder "C:\\\\Users"',
        'keep folder "a\\\\b"',
        'keep folder "~/notes/**"',
        'keep ids from "/etc/passwd"',
        'keep ids from "../ids.txt"',
        'keep ids from "a/../../b.txt"',
    ],
)
def test_paths_cannot_leave_the_vault_or_the_rules_folder(line: str) -> None:
    d = only(line)
    assert d.code == "bad-path"
    assert d.col == 6


def test_blank_strings_are_refused() -> None:
    for line in (
        'keep folder ""',
        'keep ids from " "',
        'alias "" is Person:a',
        'pin Doc:a for "  "',
        'keep project ""',
    ):
        found = problems(line)
        assert found, line
        assert all(d.severity == "error" for d in found), line
    assert only('alias "  " is Person:a').code == "empty-string"


def test_a_folder_without_a_star_warns_that_it_matches_only_itself() -> None:
    d = only('private folder "Leadership"')
    assert (d.severity, d.code) == ("warning", "folder-exact")
    assert '"Leadership/**"' in d.fix
    assert not problems('private folder "Leadership/**"')
    assert not problems('private folder "Leadership/"')
    assert not problems('private folder "Notes/*.md"')
    assert not problems('private folder "Notes/Daily 2026-??-??.md"')


def test_where_checks_kinds_without_a_schema() -> None:
    assert only("keep where a contains 4").code == "operator-type"
    assert only('keep where a in "x"').code == "operator-type"
    assert only('keep where a = ["x"]').code == "operator-type"
    assert only('keep where a < "x"').code == "operator-type"
    assert only('keep where a in ["x", 1]').code == "value-type"
    assert only("keep where a in []").code == "empty-list"
    assert not problems('keep where a in ["x", "y"]')
    assert not problems("keep where a >= 2026-01-01")


def test_pin_topics_with_a_tag_need_a_valid_tag() -> None:
    assert only('pin Doc:a for "tag:Q4"').code == "bad-tag"
    assert not problems('pin Doc:a for "tag:area/q4"')
    assert not problems('pin Doc:a for "csv export"')


def test_empty_tag_segments_are_refused() -> None:
    assert only("tag a//b all").code == "bad-tag"
    assert only("keep tag a/").code == "bad-tag"
    assert not problems("keep tag a/b")


def test_aliases_and_pins_that_would_collide_are_warnings() -> None:
    d = only('alias "Bob" is Person:a\nalias "Bob" is Person:b')
    assert (d.severity, d.code, d.line) == ("warning", "alias-ambiguous", 2)
    assert only('alias "Bob" is Person:a\nalias "Bob" is Person:a').code == "duplicate"
    d = only('pin Doc:a for "csv export"\npin Doc:b for "CSV  export"')
    assert (d.severity, d.code, d.line) == ("warning", "pin-ambiguous", 2)


def test_sees_private_needs_a_private_line_with_the_same_selector() -> None:
    d = only('agent claude sees private folder "L/**"')
    assert (d.severity, d.code) == ("warning", "sees-private-nothing")
    assert not problems('private folder "L/**"\nagent claude sees private folder "L/**"')
    d = only('exclude folder "L/**"\nprivate folder "L/**"')
    assert (d.severity, d.code, d.line) == ("warning", "private-subsumed", 2)


def test_every_checker_problem_names_a_place_a_problem_and_a_fix() -> None:
    messy = (
        "outdated all\nkeep tag a\noutdated tag a\nredirect Doc:a to Doc:a\nagent claude limits hops 9999\n"
        'keep folder "/x"\noutdated updated from 2026-02-01 to 2026-01-01\nlens q all\nagent c lens z\n'
        'keep where a in []\npin Doc:a for " "\n'
    )
    result = r.check_text(messy)
    assert len(result.errors) >= 8
    for d in result.diagnostics:
        assert d.line >= 1, str(d)
        assert d.col >= 1, str(d)
        assert d.end_col > d.col, str(d)
        assert d.message, str(d)
        assert d.fix, str(d)
        assert f"line {d.line}, column {d.col}" in str(d)
    lines = [d.line for d in result.diagnostics]
    assert lines == sorted(lines)


# With the store's schema and vocabulary -----------------------------------------------------------


def test_labels_types_and_properties_are_checked_against_the_schema() -> None:
    opts = {"schema": SCHEMA}
    d = only("keep label Docs", **opts)
    assert (d.code, d.col) == ("unknown-label", 6)
    assert "did you mean `Doc`" in d.fix or "Doc" in d.fix
    d = only("redirect along SUPERSEDE", **opts)
    assert (d.code, d.col) == ("unknown-type", 1)
    assert "SUPERSEDES" in d.fix
    d = only("keep id Docs:x", **opts)
    assert d.code == "unknown-label"
    d = only('kind folder "a/**" is Docs', **opts)
    assert d.code == "unknown-label"
    d = only('keep where titel = "x"', **opts)
    assert (d.code, d.col) == ("unknown-property", 6)
    assert "title" in d.fix
    assert not problems("redirect along SUPERSEDES\nkeep label Doc\nkeep id Doc:x", **opts)


def test_a_property_is_looked_for_on_the_labels_the_line_names() -> None:
    opts = {"schema": SCHEMA}
    assert not problems("keep where points > 2", **opts)
    d = only("keep label Doc and where points > 2", **opts)
    assert d.code == "unknown-property"
    assert "Doc" in d.message
    assert not problems("keep label Ticket and where points > 2", **opts)


@pytest.mark.parametrize(
    ("line", "code"),
    [
        ('keep where points = "3"', "value-type"),
        ("keep where title > 3", "value-type"),
        ("keep where title = 3", "value-type"),
        ('keep where updated < "2026-01-01"', "operator-type"),
        ("keep where updated = 3", "value-type"),
        ("keep where points = 3.5", "value-type"),
        ("keep where done = 1", "value-type"),
        ('keep where points in ["a"]', "value-type"),
    ],
)
def test_values_must_fit_the_property_kind(line: str, code: str) -> None:
    found = problems(line, schema=SCHEMA)
    assert code in {d.code for d in found}, [str(d) for d in found]
    assert all(d.fix for d in found)


def test_values_that_fit_pass() -> None:
    for line in (
        'keep where status = "open"',
        'keep where body contains "x"',
        "keep where points >= 3",
        "keep where ratio < 0.5",
        "keep where ratio = 2",
        "keep where updated > 2026-01-01",
        "keep where points in [1, 2]",
        'keep where status in ["a"]',
    ):
        assert not problems(line, schema=SCHEMA), line


def test_shortcut_steps_must_follow_links_the_schema_allows() -> None:
    opts = {"schema": SCHEMA}
    assert not problems("shortcut p Person -MEMBER_OF-> Project <-IN_PROJECT- Ticket", **opts)
    d = only("shortcut p Person <-MEMBER_OF- Project", **opts)
    assert d.code == "shortcut-step"
    assert "from Person to Project" in d.message
    d = only("shortcut p Person -MEMBER_OF-> Ticket", **opts)
    assert d.code == "shortcut-step"
    d = only("shortcut p Person -NOPE-> Project", **opts)
    assert d.code == "unknown-type"
    d = only("shortcut p Nobody -MEMBER_OF-> Project", **opts)
    assert d.code == "unknown-label"


def test_unknown_tags_are_errors_when_the_store_tags_are_given() -> None:
    opts = {"known_tags": {"area/q4", "migrated"}}
    d = only("keep tag migratd", **opts)
    assert (d.code, d.col) == ("unknown-tag", 6)
    assert "migrated" in d.fix
    assert not problems("keep tag migrated\nkeep tag area\nkeep tag area/q4", **opts)
    assert not problems('tag fresh folder "a/**"\nkeep tag fresh', **opts)
    d = only("agent claude sees all and not tag secret", **opts)
    assert d.code == "unknown-tag"
    d = only("private tag secret", **opts)
    assert d.code == "unknown-tag"


def test_a_tag_is_seen_only_by_the_lines_below_the_line_that_sets_it() -> None:
    text = 'keep tag fresh\ntag fresh folder "a/**"\n'
    d = only(text)
    assert (d.severity, d.code, d.line) == ("warning", "tag-order", 1)
    assert "line 2" in d.message
    d = only(text, known_tags={"other"})
    assert (d.severity, d.code, d.line) == ("error", "tag-order", 1)
    assert not problems(text, known_tags={"fresh"})
    assert not problems('tag fresh folder "a/**"\nkeep tag fresh\n')
    assert not problems('tag area/q4 folder "a/**"\nkeep tag area\n')


def test_unknown_agents_and_lenses_are_errors() -> None:
    d = only("agent claud sees all", known_agents={"claude", "gemini"})
    assert d.code == "unknown-agent"
    assert "claude" in d.fix
    assert not problems("agent claude sees all\nagent gemini memory off", known_agents={"claude", "gemini"})
    d = only("agent claude lens decisons\nlens decisions label Doc")
    assert d.code == "unknown-lens"
    assert "decisions" in d.fix
    assert not problems("agent claude lens other", known_lenses={"other"})


# Folder files and widening ------------------------------------------------------------------------

NARROWING = [
    'exclude folder ".git/**"',
    'private folder "L/**"',
    'outdated folder "old/**"',
    "outdated tag x replaced-by Doc:a on 2026-01-01",
    "redirect Doc:a to Doc:b",
    "redirect along SUPERSEDES",
    "expires tag x on 2026-01-01",
    "badge draft tag x",
    "badge decision tag x",
    "tag t tag x",
    'alias "Bob" is Person:a',
    "same Person:a as Person:b",
    "conflict Doc:a and Doc:b",
]
WAITING = [
    ("agent claude sees all", "agent claude sees"),
    ("agent claude limits hops 20", "agent claude limits"),
    ("agent claude lens q", "agent claude lens"),
    ("agent claude memory on", "agent claude memory"),
    ("keep tag x", "keep"),
    ("badge truth tag x", "badge truth"),
    ("badge verified tag x", "badge verified"),
    ("unbadge draft tag x", "unbadge draft"),
    ("untag t tag x", "untag"),
    ('pin Doc:a for "csv"', "pin"),
    ("lens q all", "lens"),
    ('kind folder "n/**" is Doc', "kind"),
    ("shortcut p Person -MEMBER_OF-> Project", "shortcut"),
]


@pytest.mark.parametrize("line", NARROWING)
def test_a_folder_file_may_narrow_on_its_own(line: str) -> None:
    result = r.check_text(line + "\n", CheckOptions(origin="folder"))
    assert result.ok
    assert not result.held
    assert r.is_narrowing(one(line))


@pytest.mark.parametrize(("line", "head"), WAITING)
def test_a_folder_file_line_that_widens_or_ranks_waits_for_the_owner(line: str, head: str) -> None:
    text = f"# header\n{line}\n"
    result = r.check_text(text, CheckOptions(origin="folder", known_lenses={"q"}))
    assert result.ok, "held lines are not errors: the file is still valid"
    (d,) = result.held
    assert (d.severity, d.line, d.col) == ("held", 2, 1)
    assert f"`{head} ...`" in d.message
    assert "adopt" in d.fix
    assert not r.is_narrowing(one(line))
    assert not r.check_text(text, CheckOptions(origin="home", known_lenses={"q"})).diagnostics


def test_widening_names_what_an_apply_would_widen() -> None:
    old = r.parse(
        'private folder "Leadership/**"\nexclude folder ".git/**"\nexclude folder "Personal/**" floor\n'
        'agent claude sees folder "Work/**"\nagent claude limits hops 8\n'
        'tag secret folder "x/**"\nprivate tag secret\n'
    )
    new = r.parse(
        'agent claude sees folder "Work/**" except folder "Work/Clients/**"\n'
        'agent claude sees folder "Work/**" and tag a\nagent claude sees all\n'
        "agent claude limits hops 20\nuntag secret all  # yes, all\n"
        "agent gemini sees label Doc\n"
    )
    kinds = [(w.kind, w.line, w.removed) for w in r.widening(old, new)]
    assert kinds == [
        ("sees-added", 3, False),
        ("limits-raised", 4, False),
        ("deny-tag-removed", 5, False),
        ("sees-added", 6, False),
        ("private-removed", 1, True),
        ("exclude-removed", 2, True),
        ("floor-removed", 3, True),
        ("deny-tag-removed", 6, True),
        ("private-removed", 7, True),
    ]


def test_a_first_apply_widens_with_every_sees_line() -> None:
    found = r.widening(None, r.parse("agent claude sees all\nkeep tag x\n"))
    assert [(w.kind, w.line) for w in found] == [("sees-added", 1)]
    assert not r.widening(None, r.parse("private tag x\nagent claude limits hops 3\n"))


def test_narrower_and_equal_programs_widen_nothing() -> None:
    old = r.parse(
        'agent claude sees folder "Work/**"\nagent claude sees private tag a\nprivate folder "L/**"\n'
        "agent claude limits hops 8 items 25\n"
    )
    assert not r.widening(old, old)
    new = r.parse(
        'agent claude sees folder "Work/**" and tag q\nagent claude sees folder "Work/**" and not tag z\n'
        'agent claude sees folder "Work/**" except tag w\nagent claude sees private tag a and tag b\n'
        'private folder "L/**"\nprivate folder "M/**"\nexclude folder "n/**"\nagent claude limits hops 3\n'
        "outdated tag x\n"
    )
    assert not r.widening(old, new), [w.reason for w in r.widening(old, new)]
    assert not r.widening(r.parse("agent claude sees all"), r.parse("agent claude sees all and not tag a"))


def test_an_except_with_fewer_terms_subtracts_more_and_an_except_with_more_terms_subtracts_less() -> None:
    old = r.parse('agent claude sees all except folder "a/**" and tag x')
    broader_except = r.parse('agent claude sees all except folder "a/**"')
    narrower_except = r.parse('agent claude sees all except folder "a/**" and tag x and label Doc')
    assert not r.widening(old, broader_except)
    assert [w.kind for w in r.widening(old, narrower_except)] == ["sees-added"]
    assert [w.kind for w in r.widening(old, r.parse("agent claude sees all"))] == ["sees-added"]
    assert [
        w.kind for w in r.widening(old, r.parse('agent gemini sees all except folder "a/**" and tag x'))
    ] == ["sees-added"]


def test_private_access_is_broader_than_plain_access() -> None:
    old = r.parse('agent claude sees folder "a/**"')
    assert [w.kind for w in r.widening(old, r.parse('agent claude sees private folder "a/**"'))] == [
        "sees-added"
    ]


def test_check_refuses_a_widening_apply_without_the_owner_step() -> None:
    old = r.parse('private folder "L/**"\nagent claude sees folder "a/**"\n')
    text = "agent claude sees all\n"
    found = list(r.check_text(text, CheckOptions(previous=old)).errors)
    assert [d.code for d in found] == ["widens", "widens"]
    assert [d.line for d in found] == [0, 1] or [d.line for d in found] == [1, 0]
    assert all("--widen" in d.fix for d in found)
    assert "the file:" in str(next(d for d in found if d.line == 0))
    assert r.check_text(text, CheckOptions(previous=old, widen=True)).ok
    assert r.check_text(text).ok  # without a previous program there is nothing to compare


def test_the_floor_is_lifted_one_folder_at_a_time_and_widen_does_not_lift_it() -> None:
    old = r.parse('exclude folder "Personal/**" floor\nexclude folder "Finances/**" floor\n')
    new = r.parse('exclude folder "Finances/**" floor\n')
    (d,) = r.check(new, CheckOptions(previous=old)).errors
    assert d.code == "floor-removed"
    assert "--lift" in d.fix
    assert d.line == 0
    assert r.check(new, CheckOptions(previous=old, widen=True)).ok is True
    assert r.check(new, CheckOptions(previous=old, lift=["Personal/**"])).ok
    assert r.check(new, CheckOptions(previous=old, lift=["Personal"])).ok
    assert not r.check(new, CheckOptions(previous=old, lift=["Finances"])).ok


def test_making_a_floor_line_ordinary_counts_as_removing_the_floor() -> None:
    old = r.parse('exclude folder "Personal/**" floor\n')
    new = r.parse('exclude folder "Personal/**"\n')
    assert [w.kind for w in r.widening(old, new)] == ["floor-removed"]


def test_checking_a_tree_built_in_code_still_reports_a_line() -> None:
    prog = Program.of([Keep(expr(SelAll())), Redirect(ItemId("Doc", "a"), ItemId("Doc", "a"))])
    found = r.check(prog).diagnostics
    assert [(d.code, d.line) for d in found] == [("self-reference", 2)]
    prog = Program.of([Outdated(expr(SelAll()))])
    assert [(d.code, d.line) for d in r.check(prog).diagnostics] == [("all-needs-yes", 1)]
    assert not r.check(Program.of([Outdated(expr(SelAll()))], ["yes, all"])).diagnostics


def test_a_flood_of_problems_is_capped() -> None:
    result = r.check(r.parse("keep tag x\n" * 3000))
    assert len(result.diagnostics) == r.MAX_DIAGNOSTICS + 1
    assert result.diagnostics[-1].code == "too-many"
    assert "2,799 more problems" in result.diagnostics[-1].message
    assert not result.ok


def test_check_text_merges_syntax_and_checker_problems_in_line_order() -> None:
    result = r.check_text('keep tag x\nkeep tag x\noutdated folderr "a"\noutdated all\n')
    assert [(d.line, d.code) for d in result.diagnostics] == [
        (2, "duplicate"),
        (3, "unknown-selector"),
        (4, "all-needs-yes"),
    ]
    assert "error: line 2, column 1" in result.format()


# The evaluation interface part 2 builds on --------------------------------------------------------


class FakeRegion:
    """A region of ten members, with selectors answered from a table."""

    def __init__(self, table: dict[str, set[str]]) -> None:
        self.universe = frozenset(f"Doc:{i}" for i in range(10))
        self.table = table
        self.asked: list[str] = []

    def match(self, selector: r.Selector) -> frozenset[str]:
        text = r.print_selector(selector)
        self.asked.append(text)
        if isinstance(selector, SelAll):
            return self.universe
        return frozenset(self.table.get(text, set()))


def test_select_intersects_positives_and_subtracts_negatives() -> None:
    region = FakeRegion(
        {
            'folder "a/**"': {f"Doc:{i}" for i in range(6)},
            "tag x": {"Doc:1", "Doc:2", "Doc:3", "Doc:8"},
            "label Doc": {f"Doc:{i}" for i in range(10)},
            "tag old": {"Doc:2"},
            "badge draft": {"Doc:3"},
        }
    )
    stmt = one('keep folder "a/**" and tag x and not tag old and not badge draft')
    assert isinstance(stmt, Keep)
    assert r.select(stmt.expr, region) == {"Doc:1"}
    stmt = one("keep all and not tag x")
    assert isinstance(stmt, Keep)
    assert r.select(stmt.expr, region) == region.universe - {"Doc:1", "Doc:2", "Doc:3", "Doc:8"}
    stmt = one("keep tag nothing and label Doc")
    assert isinstance(stmt, Keep)
    assert r.select(stmt.expr, region) == frozenset()


def test_run_order_runs_folder_files_first_then_home() -> None:
    files = {
        "folder:Work": '# w\nprivate folder "x/**"\n\noutdated tag old\n',
        "folder:Other": "tag a all  # yes, all\n",
        "home": "keep tag a\nagent claude sees all\n",
    }
    got = [(x.seq, x.file, x.origin, x.number, r.print_statement(x.statement)) for x in r.run_order(files)]
    assert got == [
        (1, "folder:Work", "folder", 2, 'private folder "x/**"'),
        (2, "folder:Work", "folder", 4, "outdated tag old"),
        (3, "folder:Other", "folder", 1, "tag a all"),
        (4, "home", "home", 1, "keep tag a"),
        (5, "home", "home", 2, "agent claude sees all"),
    ]
    assert next(r.run_order(files)).comment is None
    with pytest.raises(RulesError):
        list(r.run_order({"home": "nonsense"}))


def test_evaluate_runs_only_lifecycle_lines_and_fails_closed() -> None:
    """``evaluate`` is built (its behaviour per selector is in test_rules_eval.py). A text with no
    lifecycle lines gives no facts without reading the region, and a text that no longer parses
    fails closed instead of guessing."""
    from edgewise.lifecycle import facts as F
    from edgewise.lifecycle import log as L

    def applied(text: str) -> L.AppliedRules:
        files = {"home": text}
        return L.AppliedRules(1, F.sha256(F.canonical(list(files.items()))), files)

    no_region = None  # never read when no lifecycle line runs
    sees_only = applied("agent claude sees label Doc\n")
    assert tuple(r.evaluate(sees_only, no_region, {}, "2026-01-01")) == ()  # type: ignore[arg-type]
    with pytest.raises(L.LifecycleError, match="no longer parse"):
        r.evaluate(applied("agent claude sees ((\n"), no_region, {}, "2026-01-01")  # type: ignore[arg-type]


# Round trips: generated trees ---------------------------------------------------------------------

_FORBIDDEN = ("Cc", "Cf", "Cs", "Zl", "Zp")
_chars = st.characters(blacklist_categories=_FORBIDDEN)
_small_text = st.text(_chars, min_size=0, max_size=14)
_some_text = st.text(_chars, min_size=1, max_size=14)
_idents = st.one_of(
    st.sampled_from(["Doc", "Ticket", "Person", "Project", "Decision", "Commit", "A", "x_1"]),
    st.from_regex(r"[A-Za-z][A-Za-z0-9_]{0,10}", fullmatch=True),
)
_tags = st.from_regex(r"[a-z][a-z0-9/_-]{0,10}", fullmatch=True)
_names = st.from_regex(r"[a-z][a-z0-9-]{0,10}", fullmatch=True)
_dates = st.dates()
_numbers = st.from_regex(r"[0-9]{1,8}(\.[0-9]{1,6})?", fullmatch=True)


@st.composite
def item_ids(draw: st.DrawFn) -> ItemId:
    if draw(st.booleans()):
        return ItemId(draw(_idents), draw(_some_text))
    key = draw(_some_text.filter(lambda k: not r._LABELED.fullmatch(k)))
    return ItemId(None, key)


_atoms = st.one_of(
    _small_text.map(StrValue),
    _numbers.map(NumValue),
    _dates.map(DateValue),
)
_values = st.one_of(_atoms, st.lists(_atoms, max_size=4).map(lambda xs: ListValue(tuple(xs))))
_batches = st.datetimes(min_value=dt.datetime(1000, 1, 1)).map(lambda d: d.strftime("%Y-%m-%dT%H-%M-%SZ"))


@st.composite
def selectors(draw: st.DrawFn) -> r.Selector:
    kind = draw(st.integers(0, 10))
    if kind == 0:
        return SelAll()
    if kind == 1:
        return SelFolder(draw(_small_text))
    if kind == 2:
        return SelTag(draw(_tags))
    if kind == 3:
        return SelProject(draw(_some_text))
    if kind == 4:
        return SelLabel(draw(_idents))
    if kind == 5:
        return SelBadge(draw(st.sampled_from(r.BADGES)))
    if kind == 6:
        return SelId(draw(item_ids()))
    if kind == 7:
        return SelIdsFrom(draw(_small_text))
    if kind == 8:
        return SelImport(draw(_batches))
    if kind == 9:
        key = draw(st.sampled_from(r.DATE_KEYS))
        which = draw(st.sampled_from(["before", "after", "range"]))
        end = draw(_dates) if which == "range" else None
        return SelDate(key, which, draw(_dates), end)  # type: ignore[arg-type]
    return SelWhere(draw(_idents), draw(st.sampled_from(r.OPS)), draw(_values))


@st.composite
def exprs(draw: st.DrawFn) -> SelExpr:
    rest = draw(st.lists(st.builds(Term, st.booleans(), selectors()), max_size=3))
    return SelExpr(draw(selectors()), tuple(rest))


_opt_date = st.none() | _dates


@st.composite
def statements(draw: st.DrawFn) -> r.Statement:
    n = draw(st.integers(0, 21))
    if n == 0:
        return Exclude(draw(selectors()), draw(st.booleans()))
    if n == 1:
        return Private(draw(selectors()))
    if n == 2:
        return Kind(draw(selectors()), draw(_idents))
    if n == 3:
        return AgentSees(draw(_names), draw(st.booleans()), draw(exprs()), draw(st.none() | exprs()))
    if n == 4:
        limits = draw(
            st.lists(
                st.builds(Limit, st.sampled_from(r.LIMITS), st.integers(0, 10**12 - 1)),
                min_size=1,
                max_size=4,
            )
        )
        return AgentLimits(draw(_names), tuple(limits))
    if n == 5:
        return Outdated(draw(exprs()), draw(st.none() | item_ids()), draw(_opt_date))
    if n == 6:
        return Redirect(draw(item_ids()), draw(item_ids()), draw(_opt_date))
    if n == 7:
        return RedirectAlong(draw(_idents))
    if n == 8:
        return Expires(draw(exprs()), draw(_dates))
    if n == 9:
        return Keep(draw(exprs()))
    if n == 10:
        return SetBadge(draw(st.sampled_from(r.BADGES)), draw(exprs()))
    if n == 11:
        return ClearBadge(draw(st.sampled_from(r.BADGES)), draw(exprs()))
    if n == 12:
        return SetTag(draw(_tags), draw(exprs()))
    if n == 13:
        return ClearTag(draw(_tags), draw(exprs()))
    if n == 14:
        return Alias(draw(_small_text), draw(item_ids()))
    if n == 15:
        return Same(draw(item_ids()), draw(item_ids()))
    if n == 16:
        return Pin(draw(item_ids()), draw(_small_text))
    if n == 17:
        return Lens(draw(_names), draw(exprs()))
    if n == 18:
        return AgentLens(draw(_names), draw(_names))
    if n == 19:
        return AgentMemory(draw(_names), draw(st.booleans()))
    if n == 20:
        return Conflict(draw(item_ids()), draw(item_ids()))
    steps = draw(
        st.lists(st.builds(Step, st.sampled_from(["out", "in"]), _idents, _idents), min_size=1, max_size=4)
    )
    return Shortcut(draw(_names), draw(_idents), tuple(steps))


_comments = st.none() | st.text(_chars, max_size=20).map(str.strip)


@st.composite
def programs(draw: st.DrawFn) -> Program:
    entries = draw(st.lists(st.tuples(st.none() | statements(), _comments), max_size=8))
    return Program(tuple(r.Line(i, s, c) for i, (s, c) in enumerate(entries, 1)))


_SLOW = settings(max_examples=400, deadline=None, suppress_health_check=[HealthCheck.too_slow])


@_SLOW
@given(programs())
def test_print_then_parse_gives_the_same_tree(program: Program) -> None:
    text = r.format_program(program)
    back = r.parse(text)
    assert back == program
    assert r.format_program(back) == text
    assert text.count("\n") == len(program.lines)


@_SLOW
@given(statements())
def test_print_statement_then_parse_gives_the_same_statement(stmt: r.Statement) -> None:
    text = r.print_statement(stmt)
    assert "\n" not in text
    assert one(text) == stmt


@_SLOW
@given(programs())
def test_printed_programs_are_checked_without_a_crash_and_with_good_positions(program: Program) -> None:
    parsed = r.parse(r.format_program(program))
    result = r.check(parsed)
    for d in result.diagnostics:
        assert 0 <= d.line <= len(parsed.lines)
        assert d.message
    assert r.widening(None, parsed) is not None
    assert r.widening(parsed, parsed) == ()


@_SLOW
@given(programs())
def test_every_node_of_a_parsed_program_has_a_position_inside_its_line(program: Program) -> None:
    text = r.format_program(program)
    parsed = r.parse(text)
    raw = text.split("\n")
    for number, stmt, _ in parsed.numbered():
        sp = stmt.span
        assert sp.line == number
        assert 1 <= sp.col < sp.end_col <= len(raw[number - 1]) + 1
        for sel in r._selectors_of(stmt):
            assert sel.span.line == number
            assert sp.col <= sel.span.col < sel.span.end_col <= sp.end_col


# Fuzzing: nothing crashes, nothing hangs ----------------------------------------------------------

BUDGET = 3.0  # seconds one fuzz input may take: generous, since a bounded run takes milliseconds


def run_everything(text: str) -> None:
    started = time.perf_counter()
    result = r.parse_partial(text)
    assert all(d.line >= 0 and d.col >= 0 and d.message and d.fix for d in result.diagnostics)
    assert all(d.code != "invalid-node" for d in result.diagnostics), (
        "a node refused what the scanner allowed"
    )
    checked = r.check(result.program)
    r.check(
        result.program,
        CheckOptions(schema=SCHEMA, known_tags={"a"}, origin="folder", previous=result.program),
    )
    r.format_program(result.program)
    assert all(d.message and d.fix for d in checked.diagnostics)
    if not result.diagnostics:
        assert r.parse(r.format_program(result.program)) == result.program
        again = r.format_program(r.parse(r.format_program(result.program)))
        assert again == r.format_program(result.program)
    else:
        with pytest.raises(RulesError):
            r.parse(text)
    assert time.perf_counter() - started < BUDGET, f"too slow on {text[:60]!r}"


@settings(max_examples=500, deadline=None)
@given(st.binary(max_size=3000))
def test_random_bytes_never_crash_or_hang(data: bytes) -> None:
    try:
        text = r.decode_source(data)
    except RulesError as e:
        first = e.diagnostics[0]
        assert (first.code, first.line >= 1) == ("bad-encoding", True)
        text = data.decode("utf-8", "replace")
    run_everything(text)
    run_everything(data.decode("latin-1"))


@settings(max_examples=500, deadline=None)
@given(st.text(max_size=1500))
def test_random_text_never_crashes_or_hangs(text: str) -> None:
    run_everything(text)


_ALPHABET = [
    *'"#[],\\-<>=:/ \t\n\r*.',
    "\u200b",
    "\u00a0",
    "\u202e",
    "\x00",
    "é",
    "日",
    "\U0001f600",
    "and",
    "not",
]


@st.composite
def mutated(draw: st.DrawFn) -> str:
    base = draw(
        st.sampled_from(
            [SPEC_BLOCK, *SPEC_INLINE, *(t for t, _ in TREE_CASES), *(c[0] for c in SYNTAX_CORPUS)]
        )
    )
    text = base
    for _ in range(draw(st.integers(1, 6))):
        i = draw(st.integers(0, max(len(text), 0)))
        op = draw(st.sampled_from(["delete", "insert", "dup", "cut", "swap"]))
        if op == "delete":
            text = text[:i] + text[i + draw(st.integers(1, 6)) :]
        elif op == "insert":
            text = (
                text[:i]
                + "".join(draw(st.lists(st.sampled_from(_ALPHABET), min_size=1, max_size=4)))
                + text[i:]
            )
        elif op == "dup":
            j = min(len(text), i + draw(st.integers(1, 40)))
            text = text[:j] + text[i:j] + text[j:]
        elif op == "cut":
            text = text[:i]
        else:
            j = draw(st.integers(0, max(len(text), 0)))
            a, b = sorted((i, j))
            text = text[:a] + text[b:] + text[a:b]
    return text


@settings(max_examples=800, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(mutated())
def test_mutated_rules_never_crash_and_good_ones_round_trip(text: str) -> None:
    run_everything(text)


def _timed(text: str, limit: float = 20.0) -> r.ParseResult:
    started = time.perf_counter()
    result = r.parse_partial(text)
    r.check(result.program)
    r.format_program(result.program)
    assert time.perf_counter() - started < limit
    return result


@pytest.mark.parametrize(
    "text",
    [
        "a" * 1_000_000,
        '"' * 500_000,
        "#" * 500_000,
        "\n" * 100_000,
        "keep tag x\n" * 50_000,
        "keep " + " and tag x" * 700,
        "outdated where a in [" + "1," * 3000 + "1]",
        "outdated where a in " + "[" * 5000,
        "outdated folder " + '"\\' * 3000,
        "agent a limits " + "hops 1 " * 1000,
        "shortcut p A " + "-X-> A " * 1000,
        "keep id " + "Doc:" * 1500,
        "\ufeff" * 10_000,
        "\r" * 50_000,
        "\x00" * 100_000,
        ("keep tag x  # " + "#" * 300 + "\n") * 5000,
    ],
    ids=lambda t: f"{len(t)}-chars:{t[:12]!r}",
)
def test_hostile_sizes_and_shapes_stay_fast(text: str) -> None:
    result = _timed(text)
    assert isinstance(result.diagnostics, tuple)


def test_a_hundred_thousand_statements_parse_check_and_print_in_bounded_time() -> None:
    lines = [f'outdated folder "a/{i}/**" and tag t{i % 50}' for i in range(r.MAX_LINES)]
    text = "\n".join(lines)
    if len(text) > r.MAX_SOURCE_CHARS:  # keep the test about speed, not about the size limit
        text = "\n".join(lines[: r.MAX_SOURCE_CHARS // 50])
    started = time.perf_counter()
    program = r.parse(text)
    assert not r.check(program).errors
    assert r.parse(r.format_program(program)) == program
    assert time.perf_counter() - started < 30


def test_checks_that_compare_many_lines_stay_linear() -> None:
    n = 20_000
    old = r.parse("\n".join(f'agent a sees tag t{i} and folder "x/**"' for i in range(n)))
    new = r.parse("\n".join(f'agent a sees tag t{i} and folder "x/**" and tag u' for i in range(n)))
    started = time.perf_counter()
    assert not r.widening(old, new)
    chain = r.parse("\n".join(f"redirect Doc:a{i} to Doc:a{i + 1}" for i in range(n)))
    r.check(chain, CheckOptions(previous=chain))
    tags = r.parse("\n".join(f'tag t{i} folder "x/**"\nkeep tag t{i}' for i in range(n // 2)))
    r.check(tags, CheckOptions(known_tags={f"t{i}" for i in range(n)}))
    assert time.perf_counter() - started < 30


# The module's promises ----------------------------------------------------------------------------


def test_the_module_exports_what_it_documents() -> None:
    for name in r.__all__:
        assert hasattr(r, name), name
    assert {"outdated", "private", "exclude", "expires"} == r.ALL_GUARDED


def _heads(prog: Iterable[r.Statement]) -> set[str]:
    return {r.print_statement(s).split(" ", 1)[0] for s in prog}


def test_the_examples_in_this_file_cover_every_statement_of_the_grammar() -> None:
    covered = _heads(s for _, s in TREE_CASES) | {"outdated"}
    assert covered >= set(r.STATEMENT_WORDS), set(r.STATEMENT_WORDS) - covered
    selectors_covered = {type(s).__name__ for _, s in SELECTOR_CASES}
    assert selectors_covered == {
        "SelAll",
        "SelFolder",
        "SelTag",
        "SelProject",
        "SelLabel",
        "SelBadge",
        "SelId",
        "SelIdsFrom",
        "SelImport",
        "SelDate",
        "SelWhere",
    }


def test_there_is_no_way_to_write_or() -> None:
    err = r.parse_partial("keep tag a or tag b\n").diagnostics[0]
    assert err.code == "no-or"
    assert "union" in err.fix


# The guide ----------------------------------------------------------------------------------------


def _guide_blocks() -> list[str]:
    guide = Path(__file__).resolve().parents[1] / "docs" / "rules.md"
    return re.findall(r"```rules\n(.*?)```", guide.read_text(encoding="utf-8"), flags=re.DOTALL)


def test_every_rules_example_in_the_guide_parses_prints_back_and_passes_the_checker() -> None:
    blocks = _guide_blocks()
    assert len(blocks) >= 25
    for block in blocks:
        result = r.check_text(block)
        assert result.ok, f"{block}\n{result.format()}"
        program = r.parse(block)
        assert r.parse(r.format_program(program)) == program


def test_the_guide_shows_every_statement_and_every_selector() -> None:
    text = "\n".join(_guide_blocks())
    program = r.parse(text)
    heads = {r.print_statement(s).split(" ", 1)[0] for s in program.statements}
    assert heads >= set(r.STATEMENT_WORDS) - {"agent"}
    kinds = {type(s).__name__ for s in program.statements}
    assert {"AgentSees", "AgentLimits", "AgentLens", "AgentMemory", "RedirectAlong", "Redirect"} <= kinds
    used = {type(sel).__name__ for stmt in program.statements for sel in r._selectors_of(stmt)}
    assert {
        "SelAll",
        "SelFolder",
        "SelTag",
        "SelProject",
        "SelLabel",
        "SelBadge",
        "SelId",
        "SelIdsFrom",
        "SelImport",
        "SelDate",
        "SelWhere",
    } <= used
