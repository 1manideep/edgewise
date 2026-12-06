"""The strict front matter reader (spec section 5): what it reads, what it refuses and says where, and that
no input, however hostile, makes it do more than one linear pass over a bounded block."""

from __future__ import annotations

import time
from datetime import UTC, date, datetime

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from edgewise.importers import front_matter as fm
from edgewise.importers.front_matter import (
    MAX_BLOCK,
    MAX_ITEMS,
    MAX_KEYS,
    MAX_SCALAR,
    FrontMatterError,
    as_text,
    has_front_matter,
    parse,
    private_hint,
    private_value,
    texts,
)


def block(*lines: str) -> str:
    return "\n".join(["---", *lines, "---", "body text", ""])


def values(*lines: str) -> dict[str, object]:
    found = parse(block(*lines))
    assert found is not None
    return dict(found.values)


def refused(*lines: str, path: str = "") -> FrontMatterError:
    with pytest.raises(FrontMatterError) as caught:
        parse(block(*lines), path)
    return caught.value


# Where a block is ----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "",
        "no front matter\n",
        "# Title\n---\nk: v\n---\n",
        "--\nk: v\n---\n",
        "---k: v\n---\n",
        "----\nk: v\n---\n",
    ],
)
def test_text_without_a_block_has_none(text: str) -> None:
    assert parse(text) is None
    assert not has_front_matter(text)


def test_an_empty_block_is_empty_not_missing() -> None:
    found = parse("---\n---\nbody\n")
    assert found is not None
    assert dict(found.values) == {}
    assert found.body_offset == len("---\n---\n")


def test_the_body_starts_after_the_closing_line() -> None:
    text = block("a: 1")
    found = parse(text)
    assert found is not None
    assert text[found.body_offset :] == "body text\n"


def test_a_block_may_end_the_file_without_a_newline() -> None:
    found = parse("---\na: 1\n---")
    assert found is not None
    assert dict(found.values) == {"a": 1}
    assert found.body_offset == len("---\na: 1\n---")


def test_windows_line_endings_and_a_byte_order_mark() -> None:
    found = parse("\ufeff---\r\nstatus: outdated\r\ntags:\r\n  - a\r\n---\r\nbody\r\n")
    assert found is not None
    assert dict(found.values) == {"status": "outdated", "tags": ("a",)}


def test_yaml_document_end_closes_a_block() -> None:
    found = parse("---\na: 1\n...\nbody\n")
    assert found is not None
    assert dict(found.values) == {"a": 1}


def test_trailing_spaces_on_the_delimiters_are_fine() -> None:
    found = parse("---  \na: 1\n---\t\nbody\n")
    assert found is not None
    assert dict(found.values) == {"a": 1}


def test_a_block_that_never_closes_is_refused_at_line_one() -> None:
    with pytest.raises(FrontMatterError) as caught:
        parse("---\na: 1\nb: 2\n", "n.md")
    assert caught.value.line == 1
    assert str(caught.value).startswith("n.md:1: ")
    assert "never closes" in str(caught.value)


# What it reads -------------------------------------------------------------------------------------------


def test_scalars_are_typed() -> None:
    got = values(
        "s: outdated",
        "t: true",
        "f: False",
        "n: null",
        "tilde: ~",
        "nothing:",
        "i: 42",
        "neg: -7",
        "zero: 0",
        "lead: 007",
        "dec: 1.10",
        "d: 2026-11-03",
        "bad_date: 2026-02-30",
        "when: 2026-11-03T09:12:44Z",
        "offset: 2026-11-03 09:12:44+02:00",
        "yes: yes",
    )
    assert got == {
        "s": "outdated",
        "t": True,
        "f": False,
        "n": None,
        "tilde": None,
        "nothing": None,
        "i": 42,
        "neg": -7,
        "zero": 0,
        "lead": "007",
        "dec": "1.10",
        "d": date(2026, 11, 3),
        "bad_date": "2026-02-30",
        "when": datetime(2026, 11, 3, 9, 12, 44, tzinfo=UTC),
        "offset": datetime(2026, 11, 3, 7, 12, 44, tzinfo=UTC),
        "yes": "yes",
    }
    assert isinstance(got["i"], int)
    assert not isinstance(got["i"], bool)


def test_huge_whole_numbers_stay_text() -> None:
    assert values("n: 123456789012345678901234567890") == {"n": "123456789012345678901234567890"}


def test_quoted_strings() -> None:
    got = values(
        r'a: "line\nbreak \"quoted\" \\ é \x41 \t|"',
        "b: 'it''s: fine # not a comment'",
        'c: ""',
        'd: "true"',
        'e: "2026-11-03"',
        'f: "[[Note]]"',
        'g: "- not a list"',
    )
    assert got == {
        "a": 'line\nbreak "quoted" \\ é A \t|',
        "b": "it's: fine # not a comment",
        "c": "",
        "d": "true",
        "e": "2026-11-03",
        "f": "[[Note]]",
        "g": "- not a list",
    }


def test_flow_lists() -> None:
    got = values(
        "a: [x, y]",
        "b: []",
        "c: [ one , 'two, still two' ,\"three\", ]",
        "d: [1, true, 2026-11-03, null]",
        "e: [[[A]], [[B|alias]]]",
        "f: [a b c, d/e]",
    )
    assert got == {
        "a": ("x", "y"),
        "b": (),
        "c": ("one", "two, still two", "three"),
        "d": (1, True, date(2026, 11, 3), None),
        "e": ("[[A]]", "[[B|alias]]"),
        "f": ("a b c", "d/e"),
    }


def test_block_lists_at_any_indent_with_comments_and_blank_lines() -> None:
    got = values("a:", "- x", "  - y z", "", "# a comment", "  - 'q: r'", "b:", "  - [[Note]]", "c: 1")
    assert got == {"a": ("x", "y z", "q: r"), "b": ("[[Note]]",), "c": 1}


def test_a_key_with_nothing_under_it_is_none() -> None:
    assert values("a:", "b: 1") == {"a": None, "b": 1}
    assert values("a:  # only a comment", "b: 1") == {"a": None, "b": 1}


def test_unquoted_wiki_links_are_text_not_nested_lists() -> None:
    assert values("replaced_by: [[Export runbook v3]]") == {"replaced_by": "[[Export runbook v3]]"}
    assert values("replaced_by: [[Export runbook v3]]  # newer") == {"replaced_by": "[[Export runbook v3]]"}
    assert values("replaced_by: [[A|b]]") == {"replaced_by": "[[A|b]]"}
    assert values("x:", "  - [[A]]  # c") == {"x": ("[[A]]",)}


def test_comments() -> None:
    got = values(
        "# first",
        "a: one # trailing",
        "b: 'two' # trailing",
        "c: x#not-a-comment",
        'd: "#kept"',
        "e: [a, b] # list",
    )
    assert got == {"a": "one", "b": "two", "c": "x#not-a-comment", "d": "#kept", "e": ("a", "b")}


def test_keys() -> None:
    got = values(
        "with space: 1",
        "url: http://example.com/a:b",
        "dotted.key: 2",
        '"quoted key": 3',
        "'single': 4",
        "a:b: 5",
    )
    assert got == {
        "with space": 1,
        "url": "http://example.com/a:b",
        "dotted.key": 2,
        "quoted key": 3,
        "single": 4,
        "a:b": 5,
    }


def test_keys_are_case_sensitive_and_order_is_kept() -> None:
    found = parse(block("Status: a", "status: b", "alpha: c"))
    assert found is not None
    assert list(found.values) == ["Status", "status", "alpha"]


def test_lines_name_where_each_key_is() -> None:
    found = parse(block("a: 1", "", "b:", "  - x", "c: 3"))
    assert found is not None
    assert dict(found.lines) == {"a": 2, "b": 4, "c": 6}


def test_unicode_survives_untouched() -> None:
    got = values(
        "title: Résumé — naïve café",
        "emoji: 🧭 map",
        "rtl: שלום",
        "cjk: 漢字",
        "comb: é",
        "k🗝: v",
        '"üñí": 1',
    )
    assert got["title"] == "Résumé — naïve café"
    assert got["emoji"] == "🧭 map"
    assert got["comb"] == "é"  # not normalized here: that is the fact layer's job
    assert got["k🗝"] == "v"
    assert got["üñí"] == 1


def test_a_second_open_bracket_in_a_wiki_list_is_still_text() -> None:
    assert values("a: [[x]]", "b: [[y]]") == {"a": "[[x]]", "b": "[[y]]"}


# What it refuses, with the line --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("lines", "line", "words"),
    [
        (["a: 1", "a: 2"], 3, "duplicate key 'a' (first on line 2)"),
        (["a:", "- x", "b: 1", "a: 2"], 5, "duplicate key"),
        (["a: &anchor 1"], 2, "anchors"),
        (["a: *alias"], 2, "aliases"),
        (["a: !!python/object/apply:os.system [ls]"], 2, "tags"),
        (["a: !tag x"], 2, "tags"),
        (["a: |", "  text"], 2, "block scalars"),
        (["a: >", "  text"], 2, "block scalars"),
        (["a: {b: 1}"], 2, "maps"),
        (["a: [{b: 1}]"], 2, "maps"),
        (["a: [[1, 2], [3]]"], 2, "list inside a list"),
        (["a: [x, [y]]"], 2, "list inside a list"),
        (["a: b: c"], 2, "nested keys"),
        (["a: [x: y]"], 2, "key: value"),
        (["a: one", "  two"], 3, "indented"),
        (["a:", "  b: 1"], 3, "indented"),
        (["x: 1", "\tb: 2"], 3, "tab"),
        (["just text"], 2, "no colon"),
        (["- orphan"], 2, "needs a key"),
        (["a: 1", "- x"], 3, "needs a key"),
        (["a:", "  - - x"], 3, "list inside a list"),
        (["a: [x, y"], 2, "never closed"),
        (['a: "never closed'], 2, "never closed"),
        (["a: 'never closed"], 2, "never closed"),
        (['a: "x" y'], 2, "after the closing quote"),
        (["a: [x] y"], 2, "after the closing ]"),
        (['a: "bad \\q escape"'], 2, "unknown escape"),
        (['a: "\\u12"'], 2, "hex digits"),
        (['a: "\\ud800"'], 2, "surrogate"),
        (['a: "\\u0000"'], 2, "control"),
        (['a: "\\U00110000"'], 2, "not a character"),
        (["a: x\u0000y"], 2, "control"),
        (["a: x\u2028y"], 2, "line-break"),
        (["a: x\x07y"], 2, "control"),
        (["a: %x"], 2, "%"),
        (["a: @x"], 2, "@"),
        (["a: `x"], 2, "backtick"),
        (["- x: 1"], 2, "needs a key"),
        (["?: 1"], 2, "cannot start"),
        (["-k: 1"], 2, "cannot start"),
        (["&k: 1"], 2, "cannot start"),
        (['"quoted" 1'], 2, "colon after the quoted key"),
        ([": 1"], 2, "empty"),
    ],
)
def test_refusals_name_the_line(lines: list[str], line: int, words: str) -> None:
    error = refused(*lines, path="notes/x.md")
    assert error.line == line
    assert error.path == "notes/x.md"
    assert words in error.message
    assert str(error) == f"notes/x.md:{line}: {error.message}"


def test_an_error_without_a_path_says_line() -> None:
    assert str(refused("a: &x")) == "line 2: anchors (&name) are not supported"


def test_the_merge_key_and_references_never_expand() -> None:
    refused("base: &b [1, 2]", "other: *b")
    refused("<<: *base")
    assert values("<<: plain") == {"<<": "plain"}  # just a key named <<, with a plain value


# Limits --------------------------------------------------------------------------------------------------


def test_a_block_over_the_size_limit_is_refused_fast() -> None:
    lines = [f"k{i}: {'x' * 60}" for i in range(MAX_BLOCK // 60)]
    started = time.perf_counter()
    error = refused(*lines)
    assert time.perf_counter() - started < 1.0
    assert "larger than" in error.message


def test_a_huge_file_that_opens_a_block_costs_no_more_than_the_limit() -> None:
    text = "---\n" + "a: 1\n" * 4_000_000  # about 20 MB, never closed
    started = time.perf_counter()
    with pytest.raises(FrontMatterError):
        parse(text)
    assert time.perf_counter() - started < 1.0


def test_a_huge_body_after_a_small_block_is_not_read() -> None:
    text = "---\na: 1\n---\n" + "word " * 4_000_000
    started = time.perf_counter()
    found = parse(text)
    assert found is not None
    assert dict(found.values) == {"a": 1}
    assert time.perf_counter() - started < 0.5


def test_a_long_line_a_long_value_and_a_long_key() -> None:
    assert "longer than" in refused("a: " + "x" * (fm.MAX_LINE + 1)).message
    assert "longer than" in refused('a: "' + "x" * (MAX_SCALAR + 1) + '"').message
    assert "longer than" in refused("k" * (fm.MAX_KEY + 1) + ": 1").message
    assert values("a: " + "x" * 8000)["a"] == "x" * 8000


def test_too_many_keys_and_too_many_items() -> None:
    assert f"more than {MAX_KEYS} keys" in refused(*[f"k{i}: 1" for i in range(MAX_KEYS + 1)]).message
    assert len(values(*[f"k{i}: 1" for i in range(MAX_KEYS)])) == MAX_KEYS
    assert "more than" in refused("a:", *[f"  - {i}" for i in range(MAX_ITEMS + 1)]).message
    assert "more than" in refused("a: [" + ", ".join(["x"] * (MAX_ITEMS + 1)) + "]").message


def test_a_billion_laughs_is_refused_on_its_first_line() -> None:
    bomb = [
        "a: &a [x, x, x, x, x, x, x, x, x]",
        "b: &b [*a, *a, *a, *a, *a, *a, *a, *a, *a]",
        "c: &c [*b, *b, *b]",
    ]
    assert refused(*bomb).line == 2


def test_ten_thousand_unclosed_brackets_cost_one_pass() -> None:
    started = time.perf_counter()
    refused("a: " + "[" * 5000)
    refused("a: " + "[[" * 3000)
    assert time.perf_counter() - started < 1.0


def test_quadratic_bait_stays_linear() -> None:
    started = time.perf_counter()
    refused("a: " + "' " * 3000 + "x")
    refused("a: [" + "'," * 3000 + "'")
    assert values("a: " + "\\" * 4000)["a"] == "\\" * 4000
    refused('a: "' + "\\" * 4000)
    assert time.perf_counter() - started < 1.0


# Value helpers -------------------------------------------------------------------------------------------


def test_as_text_and_texts() -> None:
    assert as_text(True) == "true"
    assert as_text(False) == "false"
    assert as_text(5) == "5"
    assert as_text(date(2026, 11, 3)) == "2026-11-03"
    assert as_text(datetime(2026, 11, 3, 9, 12, 44, tzinfo=UTC)) == "2026-11-03T09:12:44Z"
    assert as_text(None) is None
    assert texts(None) == []
    assert texts("a") == ["a"]
    assert texts(("a", 1, None)) == ["a", "1", None]


@pytest.mark.parametrize(
    ("value", "fenced"),
    [
        (True, True),
        (False, False),
        (None, False),
        ("true", True),
        ("yes", True),
        ("on", True),
        ("maybe", True),
        ("no", False),
        ("off", False),
        ("false", False),
        ("0", False),
        ("", False),
        (0, False),
        (1, True),
        (("a",), True),
        ((), False),
        ((False, "no"), False),
    ],
)
def test_private_only_a_plain_no_leaves_a_note_public(value: object, fenced: bool) -> None:
    assert private_value(value) is fenced  # type: ignore[arg-type]


def test_private_hint_reads_a_block_that_does_not_parse() -> None:
    assert private_hint("---\nprivate: true\na: &x\n---\nbody")
    assert private_hint("---\nPrivate:  Yes   # note\na: {\n---\n")
    assert private_hint('---\nprivate: "true"\nprivate: false\n---\n')
    assert not private_hint("---\nprivate: false\na: &x\n---\n")
    assert not private_hint("---\nprivate: no\n---\n")
    assert not private_hint("---\nprivate:\n---\n")
    assert not private_hint("---\nnot_private: true\n---\n")
    assert not private_hint("no block\nprivate: true\n")
    assert not private_hint("---\na: 1\n---\nprivate: true\n")  # in the body, not the block
    assert private_hint("\ufeff---\r\nprivate: true\r\n---\r\n")


# Fuzzing: nothing but FrontMatterError, and fast ---------------------------------------------------------

_pieces = st.sampled_from(
    [
        *("---", "a: 1", "b:", "- x", "  - y", "[", "]", "{", "}", "&a", "*a", "!t", "|", ">", '"', "'"),
        *("#", ": ", ":", "\t", "\\", "\r", "[[", "]]", "true", "null", "2026-11-03", "\u00e9", "\u2028"),
        *("\x00", "private: true", "k: [a, b]", "- - z", "...", ","),
    ]
)


@settings(max_examples=400, deadline=2000, suppress_health_check=[HealthCheck.too_slow])
@given(st.lists(st.one_of(_pieces, st.text(max_size=12)), max_size=40).map("\n".join))
def test_no_input_raises_anything_but_front_matter_error(text: str) -> None:
    problems: list[tuple[int, str]] = []
    for candidate in (text, "---\n" + text, "---\n" + text + "\n---\n"):
        try:
            found = parse(candidate, "f.md")
        except FrontMatterError as e:
            problems.append((e.line, e.path))
            continue
        if found is not None:
            for key, value in found.values.items():
                assert 0 < len(key) <= fm.MAX_KEY
                items = value if isinstance(value, tuple) else (value,)
                for item in items:
                    assert item is None or isinstance(item, str | bool | int | date | datetime)
        private_hint(candidate)
    assert all(line >= 1 and path == "f.md" for line, path in problems)


@settings(max_examples=200, deadline=2000)
@given(
    st.dictionaries(
        st.from_regex(r"[a-z][a-z0-9_]{0,10}", fullmatch=True),
        st.from_regex(r"[A-Za-z][A-Za-z0-9 ]{0,20}", fullmatch=True),
        max_size=8,
    )
)
def test_a_dump_of_plain_pairs_reads_back(pairs: dict[str, str]) -> None:
    lines = [f"{k}: {v}" for k, v in pairs.items()]
    found = parse(block(*lines))
    assert found is not None
    got = dict(found.values)
    for key, value in pairs.items():
        expected: object = value
        if value in ("true", "false", "null", "True", "False", "TRUE", "FALSE", "Null", "NULL"):
            continue  # typed words: covered above
        assert got[key] == expected.strip()  # type: ignore[attr-defined]
