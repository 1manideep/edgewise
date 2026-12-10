"""The ``brief`` tool's arguments, read leniently (``brief_args``): a guess never dead-ends the call.

Every cause found in the paid relate runs' transcripts has a case here: a label passed as a link type in
any case or spelling ("adr", "issue", "File", "PullRequest", "pull_request", "module"), a link type the
region does not have ("MODIFIES", "AFFECTS"), and the shapes a model may get wrong (one string where a
list was asked, a key as a number, a history written as text, a missing question). The fence tests build a
region that leaves out the only items carrying a label and a link type the scope allows, and check that
the line which lists the names a caller may pass never names either. Property tests throw many wrong
arguments at the reader and the engine: never an exception, always a brief or the one refusal, never a
name outside the region.
"""

from __future__ import annotations

import asyncio
import re
import shutil
import tempfile
import threading
from collections.abc import Iterator, Sequence
from functools import cache
from pathlib import Path
from typing import Any

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from edgewise import brief_args
from edgewise.bench.arm_edgewise_v2 import CREW_SCOPE
from edgewise.bench.arms import EdgewiseArm, edgewise_tool_specs
from edgewise.brief import BUDGET_CHARS, Briefer, Lexicon, plan
from edgewise.brief_args import NO_QUESTION, Reading, read, resolve
from edgewise.connect import RegionGraph
from edgewise.mcp_server import build_server
from tests.relate_briefs import MANIFEST, SCOPES, STORE, need_store, private_ids

ROOT = Path(__file__).resolve().parents[1]

# A small repository's schema, as the relate world's contributor sees it, plus what only private items
# carry: ``Advisory`` items and their ``AFFECTS`` links. The scope below allows both (the worst case for the
# fence), but the region leaves out every advisory, so neither is a name of the region.
LABELS = ("ADR", "Advisory", "Commit", "File", "Issue", "Module", "Person", "PullRequest", "Release")
TYPES = (
    "AFFECTS",
    "AUTHORED_BY",
    "FIXES",
    "INCLUDES",
    "IN_MODULE",
    "MERGED_AS",
    "REFERENCES",
    "SUPERSEDES",
    "TOUCHES",
)
LINKS = [
    ("ADR:ADR-7", "SUPERSEDES", "ADR:ADR-1"),
    ("ADR:ADR-7", "SUPERSEDES", "ADR:ADR-2"),
    ("ADR:ADR-3", "SUPERSEDES", "ADR:ADR-9"),
    ("ADR:ADR-3", "REFERENCES", "ADR:ADR-7"),
    ("Commit:c1", "TOUCHES", "File:a.rs"),
    ("Commit:c2", "TOUCHES", "File:a.rs"),
    ("Commit:c1", "TOUCHES", "File:b.rs"),
    ("File:a.rs", "IN_MODULE", "Module:core"),
    ("File:b.rs", "IN_MODULE", "Module:core"),
    ("PullRequest:20", "MERGED_AS", "Commit:c1"),
    ("PullRequest:20", "FIXES", "Issue:14"),
    ("PullRequest:20", "AUTHORED_BY", "Person:bob"),
    ("Release:v1", "INCLUDES", "Commit:c1"),
    ("Advisory:GHSA-1", "AFFECTS", "Module:core"),  # private: the region leaves it out
]
TITLES = {
    "ADR:ADR-1": "Old storage layout",
    "ADR:ADR-2": "Old wire format",
    "ADR:ADR-3": "Observability of plans",
    "ADR:ADR-7": "Storage and wire, together",
    "ADR:ADR-9": "Graph floor",
    "Commit:c1": "first commit",
    "Commit:c2": "second commit",
    "File:a.rs": "a.rs",
    "File:b.rs": "b.rs",
    "Module:core": "core",
    "PullRequest:20": "fix(core): read the truncated remainder",
    "Issue:14": "Copyright holder",
    "Person:bob": "bob",
    "Release:v1": "v1",
    "Advisory:GHSA-1": "Secret advisory",
}
PRIVATE = "Advisory:GHSA-1"
# The region's own names: what a note may list, and all it may list.
REGION_TYPES = tuple(t for t in TYPES if t != "AFFECTS")
REGION_LABELS = tuple(label for label in LABELS if label != "Advisory")


def region(leave_out: Sequence[str] = (PRIVATE,)) -> tuple[RegionGraph, Lexicon]:
    """The region graph and lexicon over every item but ``leave_out``, as the walker builds them: a link
    to an item outside the region is not in the graph."""
    every = sorted({a for a, _, _ in LINKS} | {b for _, _, b in LINKS} | set(TITLES))
    members = [i for i in every if i not in leave_out]
    g = RegionGraph.build(members, lambda i: i.partition(":")[0], LINKS, lambda *_: True)
    return g, Lexicon.build({i: t for i, t in TITLES.items() if i in members})


def briefer(leave_out: Sequence[str] = (PRIVATE,)) -> Briefer:
    g, lex = region(leave_out)
    return Briefer(graph=g, lex=lex, schema_types=TYPES, allowed_types=TYPES, labels=LABELS)


def no_fields(ids: list[str]) -> dict[str, dict[str, object]]:
    return {}


def no_hit(question: str) -> str | None:
    return None


def reading(question: object = "Which ADR supersedes ADR-9?", **args: Any) -> Reading:
    """The call read by the walker (``read``), then its guesses by the engine on the small region."""
    got = read(question, args.get("keys"), args.get("types"), args.get("history", False), allowed=TYPES)
    return resolve(got, *briefer().region_names())


def told(r: Reading) -> str:
    """The note line a brief on the small region ends with for ``r``."""
    return brief_args.note(r, *briefer().region_names())


# Reading each cause found in the transcripts -----------------------------------------------------------


@pytest.mark.parametrize(
    ("given", "kinds"),
    [
        (["adr"], ["ADR"]),  # a label's name, lower case
        (["ADR"], ["ADR"]),
        (["issue"], ["Issue"]),
        (["File"], ["File"]),
        (["Commit", "Release"], ["Commit", "Release"]),
        (["PullRequest"], ["PullRequest"]),  # a label written as one word
        (["pull_request"], ["PullRequest"]),  # ... with an underscore
        (["pull requests"], ["PullRequest"]),  # ... as words, plural
        (["PRs"], ["PullRequest"]),  # ... by its initials
        (["Person"], ["Person"]),
        (["PullRequest", "Person"], ["PullRequest", "Person"]),
    ],
)
def test_a_label_passed_as_a_type_is_the_asked_kind(given: list[str], kinds: list[str]) -> None:
    r = reading(types=given)
    assert (list(r.types), list(r.kinds), r.ignored) == ([], kinds, {})


@pytest.mark.parametrize(
    ("given", "types"),
    [
        (["SUPERSEDES"], ["SUPERSEDES"]),  # exact: read as it always was
        (["supersedes"], ["SUPERSEDES"]),  # another case
        (["Supersedes"], ["SUPERSEDES"]),
        (["superseded"], ["SUPERSEDES"]),  # another form of the word
        (["fixed by"], ["FIXES"]),  # as words
        (["Fixes"], ["FIXES"]),
        (["authored_by"], ["AUTHORED_BY"]),
        (["AuthoredBy"], ["AUTHORED_BY"]),  # camel case
        (["touched"], ["TOUCHES"]),
        (["module"], ["IN_MODULE"]),  # a type's word wins over a label: types are link types
        (["merged"], ["MERGED_AS"]),
    ],
)
def test_a_type_in_another_case_or_written_as_words_is_that_type(given: list[str], types: list[str]) -> None:
    r = reading(types=given)
    assert (list(r.types), list(r.kinds), r.ignored) == (types, [], {})


def test_a_name_that_names_nothing_is_left_out_and_the_note_lists_the_regions_names() -> None:
    r = reading(types=["MODIFIES", "SUPERSEDES"])
    assert r.types == ("SUPERSEDES",)
    assert r.ignored == {"types": ['"MODIFIES"']}
    line = told(r)
    assert line == (
        'Left out types "MODIFIES": no such link type or kind here. Link types: '
        + ", ".join(REGION_TYPES)
        + "; kinds: "
        + ", ".join(REGION_LABELS)
        + "."
    )
    assert "\n" not in line


def test_a_type_only_private_items_carry_reads_as_a_name_that_exists_nowhere() -> None:
    """The fence: AFFECTS is in the schema and the scope allows it, but only an advisory outside the
    region carries it. A guess at it is answered exactly as a guess at nothing: the same words, and the
    listed names are the region's alone (no AFFECTS, no Advisory)."""
    secret = told(reading(types=["affects"]))
    nothing = told(reading(types=["zzzz"]))
    assert secret == nothing.replace('"zzzz"', '"affects"')
    assert reading(types=["AFFECTS"]).types == ("AFFECTS",)  # the scope allows it: read as before ...
    names = re.split(r"[^A-Za-z_]+", secret.split("Link types:", 1)[1])
    assert "AFFECTS" not in names
    assert "Advisory" not in names


def test_the_region_names_leave_out_what_only_items_outside_carry() -> None:
    assert briefer().region_names() == (REGION_TYPES, REGION_LABELS)
    assert briefer(leave_out=()).region_names() == (
        TYPES,
        LABELS,
    )  # the same graph with it, to show it can fail


@pytest.mark.parametrize(
    ("args", "keys", "ignored"),
    [
        ({"keys": "ADR-9"}, ["ADR-9"], {}),  # one string where a list was asked
        ({"keys": 1165}, ["1165"], {}),  # an issue number as a number
        ({"keys": [1165, "ADR-9"]}, ["1165", "ADR-9"], {}),
        ({"keys": [1.5, None, {"id": 1}, True]}, [], {"keys": ["1.5", "null", '{"id": 1}', "true"]}),
        ({"keys": {"id": "ADR-9"}}, [], {"keys": ['{"id": "ADR-9"}']}),
        ({"keys": None}, [], {}),
        ({"keys": []}, [], {}),
    ],
)
def test_keys_of_any_shape(args: dict[str, Any], keys: list[str], ignored: dict[str, list[str]]) -> None:
    r = reading(**args)
    assert (list(r.keys), r.ignored) == (keys, ignored)


@pytest.mark.parametrize(
    ("given", "types", "kinds", "ignored"),
    [
        ("SUPERSEDES", ["SUPERSEDES"], [], {}),  # one string where a list was asked
        ("adr", [], ["ADR"], {}),
        (5, [], [], {"types": ["5"]}),
        ({"SUPERSEDES": 1}, [], [], {"types": ['{"SUPERSEDES": 1}']}),
        ([None, 3, "adr"], [], ["ADR"], {"types": ["null", "3"]}),
        ("", [], [], {}),  # nothing given
        ([], [], [], {}),
        (None, [], [], {}),
    ],
)
def test_types_of_any_shape(
    given: object, types: list[str], kinds: list[str], ignored: dict[str, list[str]]
) -> None:
    r = reading(types=given)
    assert (list(r.types), list(r.kinds), r.ignored) == (types, kinds, ignored)


@pytest.mark.parametrize(
    ("given", "history", "ignored"),
    [
        (True, True, {}),
        (False, False, {}),
        ("true", True, {}),
        (" False ", False, {}),
        ("yes", False, {"history": ['"yes"']}),
        (1, False, {"history": ["1"]}),
        (None, False, {"history": ["null"]}),
    ],
)
def test_history_of_any_shape(given: object, history: bool, ignored: dict[str, list[str]]) -> None:
    r = reading(history=given)
    assert (r.history, r.ignored) == (history, ignored)


def test_the_question_of_any_shape() -> None:
    assert reading(["Which ADR", "supersedes ADR-9?"]).question == "Which ADR supersedes ADR-9?"
    stand_in = reading(None, keys=["ADR-9"])
    assert (stand_in.question, stand_in.stand_in) == ("ADR-9", True)
    assert told(stand_in) == "No question was given, so this brief is for the keys."
    assert reading("  ", keys=[9]).question == "9"
    for nothing in (None, "", "   ", 7, [], [1, 2], {"q": "x"}):
        assert reading(nothing).question is None  # with no key either, only the refusal is left


def test_a_valid_call_reads_exactly_as_given_and_tells_nothing() -> None:
    r = reading(keys=["ADR-9", "c1"], types=["SUPERSEDES", "TOUCHES"], history=True)
    assert (r.question, r.keys, r.types, r.guesses, r.kinds, r.history) == (
        "Which ADR supersedes ADR-9?",
        ("ADR-9", "c1"),
        ("SUPERSEDES", "TOUCHES"),
        (),
        (),
        True,
    )
    assert not r.told
    assert told(r) == ""


def test_what_a_note_echoes_is_one_short_line() -> None:
    r = reading(types=["x" * 500, "a\nb\x1b[31m", *[f"N{i}" for i in range(9)]])
    line = told(r)
    assert "\n" not in line
    assert "\x1b" not in line
    assert '"' + "x" * (brief_args.ECHO_CHARS - 3) + '..."' in line
    assert "and 7 more:" in line


# The engine with a reading --------------------------------------------------------------------------------


def test_a_label_guess_is_the_asked_kind_only_when_the_question_names_none() -> None:
    g, lex = region()
    asked = plan("What came after ADR-9?", lex, g, schema_types=TYPES, allowed_types=TYPES, labels=LABELS)
    guessed = plan(
        "What came after ADR-9?",
        lex,
        g,
        schema_types=TYPES,
        allowed_types=TYPES,
        labels=LABELS,
        asked_kinds=["ADR"],
    )
    assert (asked.kinds, guessed.kinds) == ([], ["ADR"])
    own = plan(
        "Which commit touched a.rs?",
        lex,
        g,
        schema_types=TYPES,
        allowed_types=TYPES,
        labels=LABELS,
        asked_kinds=["ADR"],
    )
    assert own.kinds == ["Commit"]  # the question's own words win


def walker_read(question: str, **args: Any) -> Reading:
    """The call as the walker reads it, before the engine resolves its guesses."""
    return read(question, args.get("keys"), args.get("types"), args.get("history", False), allowed=TYPES)


def test_a_brief_with_a_label_guess_is_the_questions_own_brief() -> None:
    b = briefer()
    q = "Which ADR supersedes ADR-9?"
    plain = b.brief(q, fields=no_fields, search=no_hit)
    r = walker_read(q, types=["adr"])
    assert r.guesses == ("adr",)
    guessed = b.brief(q, types=list(r.types), fields=no_fields, search=no_hit, told=r)
    assert guessed.text == plain.text
    assert "ADR-3" in plain.text


def test_a_label_guess_sets_the_asked_kind_of_a_question_that_names_none() -> None:
    b = briefer()
    q = "What did ADR-3 replace?"
    plain = b.brief(q, fields=no_fields, search=no_hit)
    guessed = b.brief(q, fields=no_fields, search=no_hit, told=walker_read(q, types=["adr"]))
    assert "Left out" not in guessed.text
    assert guessed.text == b.brief(q, asked_kinds=["ADR"], fields=no_fields, search=no_hit).text
    assert {"ADR:ADR-9"} <= set(guessed.nodes)
    assert {"ADR:ADR-9"} <= set(plain.nodes)


def test_a_type_guess_is_followed_as_the_type_it_names() -> None:
    b = briefer()
    q = "What does ADR-3 link to?"
    want = b.brief(q, types=["SUPERSEDES"], fields=no_fields, search=no_hit)
    got = b.brief(q, fields=no_fields, search=no_hit, told=walker_read(q, types=["superseded"]))
    assert got.text == want.text
    assert "ADR-9" in got.text


def test_a_brief_with_a_bad_type_ends_with_the_note_and_keeps_to_its_budget() -> None:
    b = briefer()
    q = "Which commits touched a.rs?"
    plain = b.brief(q, fields=no_fields, search=no_hit)
    r = walker_read(q, types=["MODIFIES"])
    line = told(reading(q, types=["MODIFIES"]))
    got = b.brief(q, fields=no_fields, search=no_hit, told=r)
    assert got.text == plain.text + "\n" + line
    assert got.nodes == plain.nodes
    # The note's room comes out of the evidence's budget: the evidence is cut as for a budget that much less.
    room = len(line) + 60
    small = b.brief(q, fields=no_fields, search=no_hit, told=r, budget=room)
    cut = b.brief(q, fields=no_fields, search=no_hit, budget=room - len(line) - 1)
    assert small.text == cut.text + "\n" + line


def test_a_reading_with_nothing_left_out_gives_the_same_bytes() -> None:
    b = briefer()
    for q, types in (("Which ADR supersedes ADR-9?", ["SUPERSEDES"]), ("What touches a.rs?", [])):
        r = walker_read(q, types=types)
        assert not r.told
        assert not r.guesses
        want = b.brief(q, types=types, fields=no_fields, search=no_hit)
        assert b.brief(q, types=list(r.types), fields=no_fields, search=no_hit, told=r) == want


# Many wrong arguments ---------------------------------------------------------------------------------------

_LEAF = st.one_of(
    st.none(),
    st.booleans(),
    st.integers(-(10**12), 10**12),
    st.floats(allow_nan=True, allow_infinity=True),
    st.text(max_size=60),
    st.sampled_from(
        [
            "adr",
            "affects",
            "Advisory",
            "advisory",
            "MODIFIES",
            "fixed by",
            "PullRequest",
            "pull_request",
            "GHSA-1",
        ]
        + list(TYPES)
        + [t.lower() for t in TYPES]
    ),
)
_ANY = st.recursive(
    _LEAF,
    lambda kids: st.one_of(
        st.lists(kids, max_size=5), st.dictionaries(st.text(max_size=8), kids, max_size=3)
    ),
)
_WORDS = re.compile(r"[A-Za-z_]+")


@settings(max_examples=300, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(question=_ANY, keys=_ANY, types=_ANY, history=_ANY)
def test_any_arguments_give_a_brief_or_the_refusal_and_never_a_name_outside_the_region(
    question: object, keys: object, types: object, history: object
) -> None:
    r = read(question, keys, types, history, allowed=TYPES)
    assert all(isinstance(x, str) for x in r.keys)
    assert set(r.types) <= set(TYPES)
    assert all(isinstance(x, str) for x in r.guesses)
    assert isinstance(r.history, bool)
    if r.question is None:
        return  # the walker refuses with NO_QUESTION
    b = briefer().brief(
        r.question[:1000],
        keys=list(r.keys),
        types=sorted(set(r.types)),
        fields=no_fields,
        search=no_hit,
        told=r,
    )
    assert len(b.text) <= BUDGET_CHARS
    assert PRIVATE not in b.nodes
    lines = b.text.splitlines()
    if "Link types:" in (lines[-1] if lines else ""):
        listed = set(_WORDS.findall(lines[-1].split("Link types:", 1)[1].split(".", 1)[0]))
        assert listed <= set(REGION_TYPES) | set(REGION_LABELS) | {"kinds", "none"}


# Through the MCP server, on world v2 ----------------------------------------------------------------------


@pytest.fixture(scope="module")
def arm(v2_store_path: Path) -> Iterator[EdgewiseArm]:
    a = EdgewiseArm(
        "E", v2_store_path, ROOT / CREW_SCOPE, tools=edgewise_tool_specs("brief"), profile="brief"
    )
    try:
        yield a
    finally:
        a.close()


def test_the_published_schema_is_the_one_it_always_was() -> None:
    async def resolve(ctx: Any) -> Any:  # pragma: no cover - never called while listing
        raise RuntimeError("listing only")

    for history in (False, True):
        tools = asyncio.run(build_server(resolve, "brief", history=history).list_tools())
        schema = next(dict(t.input_schema) for t in tools if t.name == "brief")
        names = {"items": {"type": "string"}, "type": "array"}
        want: dict[str, Any] = {"question": {"type": "string"}, "keys": names, "types": names}
        if history:
            want["history"] = {"default": False, "description": "Include outdated items.", "type": "boolean"}
        assert schema == {"properties": want, "required": ["question"], "type": "object"}


def test_a_valid_call_is_the_walkers_brief(arm: EdgewiseArm) -> None:
    got = arm.call(
        "brief", {"question": "Which tickets block QRY-49?", "keys": ["QRY-49"], "types": ["BLOCKS"]}
    )
    assert not got.is_error
    assert "QRY-49" in got.text
    assert "Left out" not in got.text


@pytest.mark.parametrize(
    "args",
    [
        {"question": "Which tickets block QRY-49?", "types": ["ticket"]},  # a label, lower case
        {"question": "Which tickets block QRY-49?", "types": ["Ticket"]},
        {"question": "Which tickets block QRY-49?", "types": ["blocks"]},  # a type, lower case
        {"question": "Which tickets block QRY-49?", "types": "BLOCKS"},  # one string
        {"question": "Which tickets block QRY-49?", "keys": "QRY-49"},
    ],
)
def test_a_guess_that_resolves_gives_the_brief_with_no_note(arm: EdgewiseArm, args: dict[str, Any]) -> None:
    got = arm.call("brief", args)
    plain = arm.call("brief", {"question": args["question"]})
    assert not got.is_error
    assert "QRY-49" in got.text
    assert "Left out" not in got.text
    assert "QRY-49" in plain.text


@pytest.mark.parametrize(
    ("args", "said"),
    [
        ({"question": "Which tickets block QRY-49?", "types": ["MODIFIES"]}, 'Left out types "MODIFIES"'),
        ({"question": "Which tickets block QRY-49?", "types": [7]}, "Left out types 7"),
        ({"question": "Which tickets block QRY-49?", "keys": [{"k": 1}]}, "Left out keys"),
        ({"question": "Which tickets block QRY-49?", "types": {"a": 1}}, "Left out types"),
    ],
)
def test_what_names_nothing_is_left_out_with_one_line(
    arm: EdgewiseArm, args: dict[str, Any], said: str
) -> None:
    got = arm.call("brief", args)
    assert not got.is_error
    assert got.text.splitlines()[-1].startswith(said)
    assert "QRY-49" in got.text


def test_a_call_with_no_question_is_one_clear_refusal(arm: EdgewiseArm) -> None:
    for args in ({}, {"types": ["BLOCKS"]}, {"question": "  "}, {"question": None}, {"question": 5}):
        got = arm.call("brief", args)
        assert got.is_error
        assert got.text == f"Error executing tool brief: {NO_QUESTION}"
    keyed = arm.call("brief", {"question": "", "keys": ["QRY-49"]})
    assert not keyed.is_error
    assert "QRY-49" in keyed.text
    assert keyed.text.endswith("No question was given, so this brief is for the keys.")


# On the relate world, the calls the paid runs made --------------------------------------------------------

# Every refused ``brief`` call of the old test and dev runs and the paid devchecks, as the model made it.
SURVEY: list[dict[str, Any]] = [
    {"question": "Which ADR supersedes ADR-0310?", "keys": ["ADR-0310"], "types": ["adr"]},
    {
        "question": "Which releases include commit d79ad080831abf62b86c89c53f6c407bfff93480?",
        "keys": ["d79ad080831abf62b86c89c53f6c407bfff93480"],
        "types": ["Release"],
    },
    {"question": "files changed by pull request 793", "types": ["File", "Commit"]},
    {"question": "commit e87c851494 release shipped", "types": ["Commit", "Release"]},
    {"question": 'Which pull request has a title containing "migrated"?', "types": ["pull_request"]},
    {"question": 'pull request titled with "migrated"', "types": ["PullRequest"]},
    {"question": "Which file has the most commits modifying it?", "types": ["MODIFIES"]},
    {"question": 'Which ADR has the word "retained" in its title?', "types": ["adr"]},
    {"question": "commit 4ff04f1db0 author", "types": ["Commit"]},
    {
        "question": "Which pull request or commit fixed issue 438, and what release contained it?",
        "types": ["PullRequest", "Commit", "Release"],
    },
    {
        "question": "Which files are in the module distribution/chocolatey?",
        "keys": ["distribution/chocolatey"],
        "types": ["module", "file"],
    },
    {"question": "Which doc is referenced most by ADRs, docs, issues and pull requests?", "types": ["Doc"]},
    {"question": "issues or advisories affecting module relate-bolt", "types": ["Issue", "Advisory"]},
    {
        "question": "issues or advisories affecting module relate-bolt",
        "types": ["AFFECTS"],
        "keys": ["surfaces/relate-bolt"],
    },
    {"question": 'Which issue has the word "sessions" in its title?', "types": ["issue"]},
    {
        "question": "Which pull request fixes issue #1165 and who is its author?",
        "keys": ["1165"],
        "types": ["PullRequest", "Person"],
    },
    {"question": "Which ADR supersedes the most other ADRs?", "types": ["adr"]},
]


@cache
def _relate_e() -> Any:
    from edgewise.bench.world_relate_repo import RelateSetup, load_world, make_relate_arm

    tmp = Path(tempfile.mkdtemp(prefix="relate-args-"))
    copy = tmp / STORE.name
    shutil.copyfile(STORE, copy)
    world = load_world("contributor", store=copy, scopes_dir=SCOPES, manifest=MANIFEST)
    setup = RelateSetup(store=copy, scopes_dir=SCOPES, manifest=MANIFEST, edgewise_profile="brief")
    arm = make_relate_arm("E", world, setup)

    def close() -> None:
        arm.close()
        shutil.rmtree(tmp, ignore_errors=True)

    threading._register_atexit(close)  # type: ignore[attr-defined]  # as tests/relate_briefs.py does
    return arm


def relate_call(args: dict[str, Any]) -> tuple[bool, str, frozenset[str]]:
    need_store()
    got = _relate_e().call("brief", args)
    return got.is_error, got.text, frozenset(str(n["id"]) for n in got.nodes)


@pytest.mark.parametrize("args", SURVEY, ids=lambda a: f"{a.get('types')}")
def test_every_refused_call_of_the_paid_runs_now_gives_a_brief(args: dict[str, Any]) -> None:
    is_error, text, shown = relate_call(args)
    assert not is_error, text
    assert not shown & private_ids()
    listed = set(_WORDS.findall(text.splitlines()[-1])) if "Left out" in text else set()
    assert not {"Advisory", "AFFECTS"} & (listed - set(_WORDS.findall(str(args.get("types")))))


def test_the_contributors_note_lists_only_its_regions_names() -> None:
    _, text, _ = relate_call(
        {"question": "Which file has the most commits modifying it?", "types": ["AFFECTS"]}
    )
    line = text.splitlines()[-1]
    assert line.startswith('Left out types "AFFECTS": no such link type or kind here. Link types: ')
    names = set(_WORDS.findall(line.split("Link types:", 1)[1]))
    assert "AUTHORED_BY" in names
    assert "SUPERSEDES" in names
    assert "PullRequest" in names
    assert not {"AFFECTS", "Advisory"} & names
    _, other, _ = relate_call(
        {"question": "Which file has the most commits modifying it?", "types": ["NOPE"]}
    )
    assert other.splitlines()[-1] == line.replace('"AFFECTS"', '"NOPE"')  # a hidden name reads as no name


def test_a_label_guess_on_the_relate_world_is_the_questions_own_brief() -> None:
    q = 'Which ADR has the word "retained" in its title?'
    _, guessed, _ = relate_call({"question": q, "types": ["adr"]})
    _, plain, _ = relate_call({"question": q})
    assert guessed == plain
    assert "Left out" not in guessed
