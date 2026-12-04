"""The title index: the planner's titles found by lookups are exactly the titles trying each one found.

The oracle is the planner as it was: every title of the region tried against the question, longest first,
and a map of every title's loose form built for each quoted name. The index must give the same plans on
messy titles: any unicode, case that changes length when lowered, punctuation at either end, repeated
titles, titles inside other titles and inside words, overlapping occurrences, all kinds of whitespace.
"""

from __future__ import annotations

import dataclasses
import pickle
import random
import re
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st

from edgewise import brief
from edgewise.bench.arm_edgewise_v2 import CREW_SCOPE
from edgewise.bench.v2 import load_questions
from edgewise.brief import Lexicon, Plan, plan, title_candidates
from edgewise.connect import RegionGraph
from edgewise.grants import Home, grant_for_store
from edgewise.title_index import MAX_TITLE, MIN_TITLE, TitleIndex, loose_form, normalize_title
from edgewise.walker import Edgewise

ROOT = Path(__file__).resolve().parents[1]
DEV = ROOT / "bench" / "v2" / "questions-dev.toml"
LABELS = ("Ticket", "Doc", "Person")
SCHEMA_TYPES = ("BLOCKS", "OWNED_BY", "MENTIONS")
ALLOWED_TYPES = ("BLOCKS", "OWNED_BY")


# The oracle: the planner before the index ---------------------------------------------------------------


def _scan(low: str, lex: Lexicon) -> list[tuple[str, list[str]]]:
    """The planner's titles before the index: every title of the region, longest first, then alphabetical."""
    return [(t, lex.titles[t]) for t in sorted(lex.titles, key=lambda t: (-len(t), t))]


def _old_loose(text: str) -> str:
    """``brief._loose`` as it was."""
    return " ".join(re.sub(r"[^0-9a-z]+", " ", text.lower()).split())


def _old_loose_ids(index: TitleIndex, text: str) -> list[str]:
    """The quoted-name lookup before the index: the loose form of every title, mapped for each question."""
    loose: dict[str, list[str]] = {}
    for t, t_ids in index.titles.items():
        loose.setdefault(_old_loose(t), []).extend(t_ids)
    ids = loose.get(_old_loose(text))
    return sorted(set(ids)) if ids else []


@contextmanager
def _as_before() -> Iterator[None]:
    """Run the planner as it was before the index, for as long as the block lasts."""
    saved = brief.title_candidates, TitleIndex.loose_ids
    brief.title_candidates = _scan  # type: ignore[assignment]
    TitleIndex.loose_ids = _old_loose_ids  # type: ignore[method-assign]
    try:
        yield
    finally:
        brief.title_candidates, TitleIndex.loose_ids = saved  # type: ignore[method-assign]


def _written_out(low: str, title: str) -> bool:
    """Whether ``title`` occurs in ``low`` with no letter or digit just before or just after it, at any of
    its occurrences, overlapping ones included."""
    n, k = len(low), len(title)
    for i in range(n - k + 1):
        j = i + k
        if (
            low.startswith(title, i)
            and (i == 0 or not low[i - 1].isalnum())
            and (j == n or not low[j].isalnum())
        ):
            return True
    return False


# Messy titles and questions -----------------------------------------------------------------------------

# Pieces that collide on purpose: a title inside another, inside a word, with its case changed, written with
# other spacing or punctuation, and characters whose lower case is longer (İ), or not what it looks like
# (the Kelvin sign lowers to k; ß has no upper-case pair in ``lower``), or not a letter at all.
PIECES = (
    "export",
    "Export",
    "exports",
    "timeout",
    "ab",
    "ab ab",
    "co-op",
    "x.y",
    "(draft)",
    "QRY-12",
    "qry-12",
    "release-bot",
    "İstanbul",
    "\u0131i",
    "STRASSE",
    "straße",
    "Σίσυφος",
    "ΣΊΣΥΦΟΣ",
    "ﬁle",
    "\u212a",  # Kelvin sign
    "café",
    "cafe\u0301",
    "中文",
    "🚀",
    "--",
    "a",
    "b",
    "#1",
    "v2.0",
    "'quoted'",
    "\u200b",
    "\uff21\uff42",
    "١٢٣",
)
SEPS = (" ", "  ", "\t", "\n", "\u00a0", "\u3000", "-", "", ", ", ". ", "/", ":", "!")
VARIANTS = (
    lambda t: t,
    str.upper,
    str.lower,
    str.title,
    str.swapcase,
    lambda t: t.replace(" ", "  "),
    lambda t: t.replace(" ", "-"),
    lambda t: f"({t})",
    lambda t: f"x{t}",
    lambda t: f"{t}s",
    lambda t: t[1:],
    lambda t: t[:-1],
)

phrases = st.lists(st.tuples(st.sampled_from(PIECES), st.sampled_from(SEPS)), min_size=1, max_size=7).map(
    lambda xs: "".join(p + s for p, s in xs)
)
any_text = st.text(max_size=48)
titles_st = st.one_of(phrases, phrases, any_text)


@dataclasses.dataclass
class Region:
    gists: dict[str, str]
    links: list[tuple[str, str, str]]

    @property
    def ids(self) -> list[str]:
        return sorted(self.gists)

    def graph(self) -> RegionGraph:
        return RegionGraph.build(self.ids, lambda i: i.partition(":")[0], self.links, lambda *_: True)


@st.composite
def regions(draw: st.DrawFn) -> Region:
    titles = draw(st.lists(titles_st, min_size=1, max_size=10))
    picks = draw(st.lists(st.integers(0, len(titles) - 1), min_size=1, max_size=24))  # repeated titles
    keys = ("QRY-12", "qry-12", "release-bot", "D-1", "x.y", "K-")
    gists = {f"{LABELS[n % 3]}:{keys[n % len(keys)]}{n}": titles[k] for n, k in enumerate(picks)}
    ids = sorted(gists)
    links = draw(
        st.lists(
            st.tuples(st.sampled_from(ids), st.sampled_from(ALLOWED_TYPES), st.sampled_from(ids)),
            max_size=2 * len(ids),
        )
    )
    return Region(gists, sorted({(a, t, b) for a, t, b in links if a != b}))


@st.composite
def questions(draw: st.DrawFn, region: Region) -> str:
    titles = sorted(set(region.gists.values()))
    keys = [i.partition(":")[2] for i in region.ids]

    def mention() -> str:
        title = draw(st.sampled_from(titles))
        return draw(st.sampled_from(VARIANTS))(title)  # type: ignore[no-any-return]

    parts = []
    for _ in range(draw(st.integers(0, 8))):
        kind = draw(st.integers(0, 6))
        if kind <= 1:
            parts.append(mention())
        elif kind == 2:
            quote = draw(st.sampled_from(('"{}"', "“{}”", '"{}')))
            parts.append(quote.format(mention()))
        elif kind == 3:
            parts.append(draw(st.sampled_from(keys)))
        elif kind == 4:
            parts.append(
                draw(st.sampled_from(("who", "which ticket", "how many", "blocks", "owned by", "docs")))
            )
        elif kind == 5:
            parts.append(draw(st.sampled_from(PIECES)))
        else:
            parts.append(draw(any_text))
        parts.append(draw(st.sampled_from(SEPS)))
    return "".join(parts)


@st.composite
def region_and_question(draw: st.DrawFn) -> tuple[Region, str, list[str]]:
    region = draw(regions())
    question = draw(questions(region))
    keys = draw(st.lists(st.sampled_from([*region.ids, *(i.partition(":")[2] for i in region.ids), "nope"])))
    return region, question, keys


def _plan(question: str, lex: Lexicon, g: RegionGraph, keys: list[str]) -> Plan:
    return plan(
        question,
        lex,
        g,
        schema_types=SCHEMA_TYPES,
        allowed_types=ALLOWED_TYPES,
        labels=LABELS,
        keys=keys,
    )


# The index is the scan ----------------------------------------------------------------------------------


@settings(max_examples=600, deadline=None)
@given(region_and_question())
@example(
    (Region({"Doc:a": "abc abc"}, []), "xabc abc abc", [])
)  # at word edges only where it overlaps itself
@example((Region({"Doc:a": "(draft) export"}, []), 'x(draft) export, "(DRAFT)  Export"', []))
@example((Region({"Doc:a": "İstanbul office", "Doc:b": "i\u0307stanbul office"}, []), "İSTANBUL OFFICE?", []))
def test_the_planner_plans_exactly_as_the_scan_did(case: tuple[Region, str, list[str]]) -> None:
    region, question, keys = case
    lex = Lexicon.build(region.gists)
    g = region.graph()
    now = _plan(question, lex, g, keys)
    with _as_before():
        before = _plan(question, lex, g, keys)
    assert now == before


@settings(max_examples=600, deadline=None)
@given(region_and_question())
def test_candidates_are_the_titles_written_out_at_word_edges(case: tuple[Region, str, list[str]]) -> None:
    region, question, _ = case
    lex = Lexicon.build(region.gists)
    low = question.lower()
    written = [t for t, _ in _scan(low, lex) if _written_out(low, t)]
    assert lex.index.candidates(low) == written
    assert title_candidates(low, lex) == [(t, lex.titles[t]) for t in written]


@settings(max_examples=400, deadline=None)
@given(
    st.dictionaries(st.text(min_size=1, max_size=12), st.just(["Doc:x"]), max_size=12), st.text(max_size=60)
)
def test_any_map_of_titles_is_indexed_exactly(titles: dict[str, list[str]], question: str) -> None:
    """Not only normalized titles: short ones, ones with spaces at the ends, upper case, anything."""
    titles.update({t: ["Doc:y"] for t in re.findall(r"\S+", question.lower())[:3]})  # some that occur
    index = TitleIndex(titles)
    low = question.lower()
    expected = sorted((t for t in titles if _written_out(low, t)), key=lambda t: (-len(t), t))
    assert index.candidates(low) == expected


@settings(max_examples=400, deadline=None)
@given(regions(), st.one_of(titles_st, st.sampled_from(PIECES)), st.sampled_from(VARIANTS))
def test_a_quoted_name_finds_what_the_loose_map_found(region: Region, text: str, variant: Any) -> None:
    index = Lexicon.build(region.gists).index
    for name in (text, variant(text), *(variant(t) for t in region.gists.values())):
        assert index.loose_ids(name) == _old_loose_ids(index, name)


@settings(max_examples=300, deadline=None)
@given(st.text(max_size=40))
def test_the_loose_form_is_what_it_was_and_settles(text: str) -> None:
    form = loose_form(text)
    assert form == _old_loose(text)
    assert loose_form(form) == form


def test_lookups_grow_with_the_question_not_the_region() -> None:
    """The same question costs the same number of lookups in a region of 60 titles and of 60,000."""

    class Counted(dict[str, list[str]]):
        lookups = 0

        def __contains__(self, key: object) -> bool:
            Counted.lookups += 1
            return super().__contains__(key)

    rng = random.Random(3)
    letters = "abcdefghij"
    every_end = {f"{a}xxxx{b}": ["Doc:base"] for a in letters for b in letters}  # every first and last letter
    every_end["abcdefghijabcdefghij"] = ["Doc:long"]  # and the longest length

    def region(size: int) -> Counted:
        titles = Counted(every_end)
        while len(titles) < size:
            word = "".join(rng.choice(letters) for _ in range(rng.randint(6, 20)))
            titles.setdefault(word, []).append(f"Doc:{len(titles)}")
        return titles

    question = "which abcdef blocks the jihgfe ticket, and does axxxxb or c-d-e-f-g-h follow from bxxxxa?"
    counts = []
    for size in (60, 60_000):
        index = TitleIndex(region(size))
        Counted.lookups = 0
        found = index.candidates(question)
        counts.append(Counted.lookups)
        assert {"axxxxb", "bxxxxa"} <= set(found)
    assert counts[0] == counts[1] > 0


# Building the index -------------------------------------------------------------------------------------


def test_titles_are_matched_spaced_and_cased_one_way() -> None:
    assert normalize_title("  Export\t timeout\n(QRY-12) ") == "export timeout (qry-12)"
    assert normalize_title("Export\u00a0\u00a0timeout") == "export timeout"
    assert normalize_title("x" * (MIN_TITLE - 1)) is None
    assert normalize_title("x" * MIN_TITLE) == "x" * MIN_TITLE
    assert normalize_title("x" * MAX_TITLE) == "x" * MAX_TITLE
    assert normalize_title("x" * (MAX_TITLE + 1)) is None
    assert normalize_title("İİİ") == "i\u0307" * 3  # six characters once lowered: counted as lowered


def test_an_index_from_pairs_is_the_lexicon_s() -> None:
    gists = {
        "Ticket:QRY-2": "Export  timeout",
        "Ticket:QRY-10": "export timeout",
        "Doc:D-1": "Export Timeout",
        "Person:ana": "Ana",  # too short to be matched as a title
        "Doc:D-2": "x" * (MAX_TITLE + 1),
        "Doc:D-3": "İstanbul office",
    }
    pairs = list(gists.items())
    random.Random(1).shuffle(pairs)
    index = TitleIndex.build(pairs)
    lex = Lexicon.build(gists)
    assert index.titles == lex.titles
    assert list(index.titles.items()) == list(lex.titles.items())  # same order, same id lists
    assert index.titles["export timeout"] == ["Doc:D-1", "Ticket:QRY-10", "Ticket:QRY-2"]
    assert TitleIndex.build(gists).titles == lex.titles
    assert len(index) == 2


def test_pairs_with_no_title_or_a_repeated_id() -> None:
    index = TitleIndex.build([("Doc:a", None), ("Doc:b", "Export timeout"), ("Doc:b", "Export timeout")])
    assert index.titles == {"export timeout": ["Doc:b"]}
    with pytest.raises(ValueError, match="Doc:b is given two different titles"):
        TitleIndex.build([("Doc:b", "Export timeout"), ("Doc:b", "Import timeout")])
    with pytest.raises(TypeError, match="Doc:c: a title is text, not int"):
        TitleIndex.build([("Doc:c", 12)])  # type: ignore[list-item]


def test_an_empty_region_and_a_short_question() -> None:
    assert TitleIndex({}).candidates("anything at all") == []
    assert TitleIndex({}).loose_ids("anything") == []
    assert TitleIndex({"": ["Doc:a"]}).candidates("") == []  # an empty title names nothing
    index = TitleIndex.build({"Doc:a": "Export timeout"})
    assert index.candidates("") == []
    assert index.candidates("export") == []
    assert index.candidates("export timeout") == ["export timeout"]


def test_a_title_is_found_only_where_it_is_written_out() -> None:
    index = TitleIndex.build(
        {
            "Doc:a": "export timeout",
            "Doc:b": "export timeout fix",
            "Doc:c": "(draft) export",
            "Doc:d": "timeout fix",
            "Doc:e": "co-op notes",
        }
    )
    low = 'did the export timeout fix land? see "(draft) export" and the xco-op notes'
    assert index.candidates(low) == ["export timeout fix", "(draft) export", "export timeout", "timeout fix"]
    assert index.candidates("the export timeouts") == []  # inside a longer word
    assert index.candidates("re-export timeout") == ["export timeout"]  # a hyphen is a word edge
    assert index.candidates("x(draft) export") == []  # a letter right before the title


def test_a_quoted_name_written_differently() -> None:
    index = TitleIndex.build(
        {
            "Ticket:QRY-12": "Export timeout (QRY-12)",
            "Ticket:QRY-13": "export timeout qry 12",
            "Doc:D-1": "Café menu",
            "Doc:D-2": "!!!!!!",
        }
    )
    assert index.loose_ids("EXPORT -- Timeout: qry/12") == ["Ticket:QRY-12", "Ticket:QRY-13"]
    assert index.loose_ids("caf menu") == ["Doc:D-1"]  # é is not a-z: it reads as a gap
    assert index.loose_ids("?!") == ["Doc:D-2"]  # nothing left of either
    assert index.loose_ids("export") == []


def test_the_lexicon_carries_its_index() -> None:
    lex = Lexicon.build({"Doc:a": "Export timeout", "Doc:b": "Import timeout"})
    assert lex.index.titles is lex.titles  # shared, not copied
    same = Lexicon(dict(lex.keys), dict(lex.titles), dict(lex.gists))
    assert same == lex
    assert same.index.candidates("the import timeout") == ["import timeout"]
    assert dataclasses.replace(lex).index.candidates("export timeout") == ["export timeout"]
    kept = pickle.loads(pickle.dumps(lex, protocol=5))  # a server that keeps its map on disk
    assert kept == lex
    assert kept.index.titles is kept.titles
    assert kept.index.candidates("export timeout") == ["export timeout"]
    assert kept.index.loose_ids("IMPORT-timeout") == ["Doc:b"]


# The bench's region -------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def crew(v2_store_path: Path, tmp_path_factory: pytest.TempPathFactory) -> Iterator[Edgewise]:
    home = Home(tmp_path_factory.mktemp("title-index-home"))
    grant = grant_for_store(
        home, v2_store_path, agent="index", scope_path=ROOT / CREW_SCOPE, ttl_seconds=3600, brief=True
    )
    ew = Edgewise.open(v2_store_path, grant=grant, home=home)
    try:
        yield ew
    finally:
        ew.close()


def _region_questions(ew: Edgewise) -> list[str]:
    """Every DEV question, and questions that write out the region's own titles in many ways."""
    _, dev = load_questions(DEV)
    out = [q.question for q in dev]
    rng = random.Random(17)
    gists = ew.briefer.lex.gists
    ids = sorted(gists)
    for n in range(120):
        a, b, c = (gists[i] for i in rng.sample(ids, 3))
        variant = VARIANTS[n % len(VARIANTS)]
        out.append(f"What blocks {variant(a)}?")
        out.append(f'How is "{variant(a)}" connected to {b.upper()}, and who owns “{c}”?')
        out.append(f"How many docs mention {a} and {c.lower()}? {rng.choice(ids).partition(':')[2]}")
    return out


def test_the_bench_region_plans_and_briefs_as_before(crew: Edgewise) -> None:
    b = crew.briefer
    questions = _region_questions(crew)
    hits = 0
    for n, q in enumerate(questions):
        args: dict[str, Any] = {
            "schema_types": b.schema_types,
            "allowed_types": b.allowed_types,
            "labels": b.labels,
        }
        now = plan(q, b.lex, b.graph, **args)
        brief_now = b.brief(q, fields=crew._field_values).text
        with _as_before():
            before = plan(q, b.lex, b.graph, **args)
            brief_before = b.brief(q, fields=crew._field_values).text
        assert now == before, f"question {n}"  # never the text: DEV questions stay out of logs
        assert brief_now == brief_before, f"question {n}"
        hits += bool(now.anchors)
    assert hits > len(questions) // 2  # the questions do name the region's items


def test_the_bench_region_s_index_from_pairs_is_the_walker_s(crew: Edgewise) -> None:
    lex = crew.briefer.lex
    index = TitleIndex.build(list(lex.gists.items()))
    assert list(index.titles.items()) == list(lex.titles.items())
    assert len(index) > 3000
