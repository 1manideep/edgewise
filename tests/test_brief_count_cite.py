"""A count brief shows every item it lists, its last one included, and its receipt names the links it used.

What an agent may cite after a brief is what the brief's text shows: an id counts as shown when it is a
word of the text, as written or with the marks a sentence or a quote put around it taken off
(``OPS-225.`` at a count line's end). The other direction matters as much: an id the text does not hold
is never shown, so never citable. Not a shorter id inside a longer one (``OPS-22`` in ``OPS-225.``), not a
path cut at a dot (``docs/a`` in ``docs/a.md.``), not a handle without its ``@``, not the root module ``.``
out of an ellipsis.

The count's links go to the brief's edges as stored, the way a walk's steps do: the receipt, the answer's
provenance, ``why`` and the ratchet read them, and none of their formats changes (a brief that walks has
always filled ``edges``; a count left it empty).
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from edgewise import (
    Edgewise,
    HashEmbedder,
    Home,
    Store,
    compile_scope,
    grant_for_store,
    ledger,
    lifecycle,
    ratchet,
    region,
)
from edgewise import brief as briefing
from edgewise.brief import Brief, Briefer
from edgewise.connect import RegionGraph
from edgewise.grants import Grant
from edgewise.lifecycle import LifeView
from edgewise.scope import Scope
from edgewise.walker import EdgewiseError
from tests.conftest import DIMS, SCOPES, test_schema

AS_OF = "2026-12-01"

# 1. Which words show an id ------------------------------------------------------------------------------

# Every id shape the worlds have: ticket keys, decision and ADR ids, doc and file paths with dots (one
# with a leading dot), commit shas, handles (one with a dot), modules (``.`` is the repo root's).
SHAPES = (
    "Ticket:OPS-225",
    "Issue:1162",
    "Decision:D-104",
    "ADR:ADR-0007",
    "Doc:docs/a.md",
    "Doc:docs/runbook.v2.md",
    "File:.github/workflows/ci.yml",
    "Commit:0070d631c3",
    "Person:ana",
    "Person:lint-bot",
    "Person:robert.chen",
    "Module:docs/adr",
)

# Where a brief writes a name, with ``{}`` for it: the end of a count line, mid-list, before "and N more",
# alone in a line, and the marks a sentence or a quote can put around it.
PLACES = (
    "Count: 3 Item, each linked to HUB: X-1, X-2, {}.",
    "Count: 3 Item, each linked to HUB: {}, X-1, X-2.",
    "Count: 3 Item, each linked to HUB: X-1, {}, X-2.",
    "Count: 40 Item, each linked to HUB: X-1, {}, and 38 more.",
    "Pinned: {}.",
    '"the old one" is {}.',
    "Is it {}? Or {}!",
    "See {}; then the rest.",
    'Named "{}".',
    "Named '{}'.",
    "Named `{}`.",
    "Named [{}].",
    "Named “{}”.",
    "It was {}...",
    "It was {}…",
)

# Ids the text does not hold, each next to the shape it could be mistaken for: a shorter or longer key, a
# path cut at a dot or missing its leading dot, a sha's prefix, a handle's part or its ``@`` form.
NEAR = {
    "Ticket:OPS-225": ("Ticket:OPS-22", "Ticket:OPS-2255", "Ticket:OPS-225.1", "Ticket:OPS"),
    "Issue:1162": ("Issue:116", "Issue:11620"),
    "Decision:D-104": ("Decision:D-10", "Decision:D-1"),
    "ADR:ADR-0007": ("ADR:ADR-000", "ADR:ADR-7"),
    "Doc:docs/a.md": ("Doc:docs/a", "Doc:docs/a.m", "Doc:a.md", "Doc:docs/a.md.bak"),
    "Doc:docs/runbook.v2.md": ("Doc:docs/runbook.v2", "Doc:docs/runbook", "Doc:runbook.v2.md"),
    "File:.github/workflows/ci.yml": ("File:github/workflows/ci.yml", "File:.github/workflows/ci"),
    "Commit:0070d631c3": ("Commit:0070d631", "Commit:0070d631c", "Commit:070d631c3"),
    "Person:ana": ("Person:an", "Person:anabel", "Person:@ana"),
    "Person:lint-bot": ("Person:lint", "Person:bot"),
    "Person:robert.chen": ("Person:robert", "Person:chen", "Person:robert.che"),
    "Module:docs/adr": ("Module:docs", "Module:adr", "Module:."),
}


def shown(lines: Sequence[str], nodes: Sequence[str]) -> list[str]:
    """The nodes a brief of ``lines`` that named ``nodes`` shows: ``_done``, the plain path's last step."""
    out = briefing._Out(lines=list(lines), nodes=list(nodes))
    return briefing._done(out, None, "count").nodes


@pytest.mark.parametrize("node_id", SHAPES)
@pytest.mark.parametrize("place", PLACES)
def test_every_id_shape_is_shown_wherever_a_brief_writes_it(node_id: str, place: str) -> None:
    key = briefing.bare(node_id)
    line = place.replace("{}", key)
    assert shown([line], [node_id]) == [node_id], line


@pytest.mark.parametrize("node_id", SHAPES)
@pytest.mark.parametrize("place", PLACES)
def test_an_id_the_text_does_not_hold_is_never_shown(node_id: str, place: str) -> None:
    line = place.replace("{}", briefing.bare(node_id))
    near = NEAR[node_id]
    assert not {briefing.bare(n) for n in near} & set(re.split(r"[\s(),:]+", line))  # none is written
    assert shown([line], near) == [], line


def test_the_root_module_is_shown_by_its_own_word_and_never_out_of_dots() -> None:
    root = "Module:."
    for line in ("It was OPS-1...", "It was OPS-1.", "Wait...", "(... more lines not shown.)", "Done!."):
        assert shown([line], [root]) == [], line
    assert shown(["Count: 2 File, each linked to . (Module: root): a.py, b.py."], [root]) == [root]


def test_a_dot_inside_an_id_stays_and_only_the_ends_lose_marks() -> None:
    words = briefing._tokens("Docs: docs/a.md. Then robert.chen, D-7. And .github/ci.yml; ok")
    assert {"docs/a.md", "robert.chen", "D-7", ".github/ci.yml"} <= words
    assert not {"docs/a", "robert", "chen", "github/ci.yml", "a.md", "md", ""} & words


def test_the_words_of_one_text_are_worked_out_once() -> None:
    briefing._tokens.cache_clear()
    text = "Count: 3 Ticket, each linked to OPS (Project: Operations): OPS-95, OPS-100, OPS-225."
    nodes = ["Project:OPS", "Ticket:OPS-95", "Ticket:OPS-100", "Ticket:OPS-225"]
    assert shown([text], nodes) == nodes
    info = briefing._tokens.cache_info()
    assert (info.misses, info.hits) == (1, len(nodes) - 1)


# The property behind both directions, over any text: each word found is a word of the text with only
# marks taken off its ends (sound), and each word with marks around it is found without them (complete).
_ALPHABET = st.sampled_from(list("aZ09-_./@#") + list(briefing._MARKS) + [" ", ",", ":", "(", ")"])


def _trimmed(word: str, found: str) -> bool:
    """Whether ``found`` is ``word`` with only openers taken off its start and closers off its end."""
    n = len(found)
    return any(
        word[i : i + n] == found
        and all(c in briefing._OPENERS for c in word[:i])
        and all(c in briefing._CLOSERS for c in word[i + n :])
        for i in range(len(word) - n + 1)
    )


@settings(max_examples=400, deadline=None)
@given(st.text(_ALPHABET, max_size=60))
def test_every_word_found_is_a_word_of_the_text_with_only_marks_taken_off(text: str) -> None:
    words = re.findall(r"[^\s(),:]+", text)
    for found in briefing._tokens(text):
        assert found, text
        assert found in words or any(_trimmed(w, found) for w in words), (text, found)
        assert found in words or any(c not in briefing._MARKS for c in found), (text, found)


_ID = st.text(st.sampled_from(list("aZ09-_./@#")), min_size=1, max_size=12).filter(
    lambda k: any(c not in briefing._MARKS for c in k)
)


@settings(max_examples=400, deadline=None)
@given(
    key=_ID,
    before=st.text(st.sampled_from(sorted(briefing._OPENERS)), max_size=3),
    after=st.text(st.sampled_from(sorted(briefing._CLOSERS)), max_size=3),
)
def test_any_key_with_marks_around_it_is_found(key: str, before: str, after: str) -> None:
    assert key in briefing._tokens(f"linked to HUB: x, {before}{key}{after} and on")


# 2. A count brief, on a region of every shape ----------------------------------------------------------

LABELS = ("Person", "Project", "Ticket", "Doc", "Decision", "ADR", "Commit", "File", "Module")
TYPES = ("IN_PROJECT", "MEMBER_OF", "DECIDED_IN", "REFERENCES", "FIXES", "IN_MODULE")
LINKS: list[tuple[str, str, str]] = [
    *((f"Ticket:OPS-{n}", "IN_PROJECT", "Project:OPS") for n in (95, 100, 225)),
    ("Ticket:OPS-22", "IN_PROJECT", "Project:QRY"),
    ("Decision:D-104", "DECIDED_IN", "Ticket:OPS-95"),
    ("Decision:D-117", "DECIDED_IN", "Ticket:OPS-95"),
    ("Decision:D-10", "DECIDED_IN", "Ticket:OPS-100"),
    ("ADR:ADR-0007", "DECIDED_IN", "Ticket:OPS-100"),
    ("ADR:ADR-0012", "DECIDED_IN", "Ticket:OPS-100"),
    ("Doc:docs/a.md", "REFERENCES", "Ticket:OPS-225"),
    ("Doc:docs/runbook.v2.md", "REFERENCES", "Ticket:OPS-225"),
    ("Doc:docs/a", "REFERENCES", "Ticket:OPS-100"),
    ("Commit:0070d631c3", "FIXES", "Ticket:OPS-225"),
    ("Commit:ddb4789b1c", "FIXES", "Ticket:OPS-225"),
    ("Commit:0070d631", "FIXES", "Ticket:OPS-100"),
    ("Person:ana", "MEMBER_OF", "Project:OPS"),
    ("Person:lint-bot", "MEMBER_OF", "Project:OPS"),
    ("Person:robert.chen", "MEMBER_OF", "Project:OPS"),
    ("Person:robert", "MEMBER_OF", "Project:QRY"),
    ("File:.editorconfig", "IN_MODULE", "Module:."),
    ("File:.github/workflows/ci.yml", "IN_MODULE", "Module:."),
    ("File:docs/adr/0007.md", "IN_MODULE", "Module:docs/adr"),
    ("File:docs/adr/0012.md", "IN_MODULE", "Module:docs/adr"),
]
TITLES = {
    n: f"{n.partition(':')[0]} {i}" for i, n in enumerate(sorted({x for a, _, b in LINKS for x in (a, b)}))
}


@dataclass(frozen=True)
class Ask:
    question: str
    key: str  # the one anchor, passed as a key
    listed: tuple[str, ...]  # what the line lists, in its order: the last is the one that was lost
    near: tuple[str, ...]  # members the line does not list, next to a listed one in shape


ASKS = (
    Ask(
        "How many tickets?",
        "Project:OPS",
        ("Ticket:OPS-95", "Ticket:OPS-100", "Ticket:OPS-225"),
        ("Ticket:OPS-22",),
    ),
    Ask("How many decisions?", "Ticket:OPS-95", ("Decision:D-104", "Decision:D-117"), ("Decision:D-10",)),
    Ask("How many ADRs?", "Ticket:OPS-100", ("ADR:ADR-0007", "ADR:ADR-0012"), ()),
    Ask("How many docs?", "Ticket:OPS-225", ("Doc:docs/a.md", "Doc:docs/runbook.v2.md"), ("Doc:docs/a",)),
    Ask(
        "How many commits?",
        "Ticket:OPS-225",
        ("Commit:0070d631c3", "Commit:ddb4789b1c"),
        ("Commit:0070d631",),
    ),
    Ask(
        "How many people?",
        "Project:OPS",
        ("Person:ana", "Person:lint-bot", "Person:robert.chen"),
        ("Person:robert",),
    ),
    Ask("How many files?", "Module:.", ("File:.editorconfig", "File:.github/workflows/ci.yml"), ()),
    Ask("How many files?", "Module:docs/adr", ("File:docs/adr/0007.md", "File:docs/adr/0012.md"), ()),
)


def _label(node_id: str) -> str:
    return node_id.partition(":")[0]


@pytest.fixture(scope="module")
def graph() -> RegionGraph:
    return RegionGraph.build(sorted(TITLES), _label, LINKS, lambda *_: True)


def _briefer(graph: RegionGraph, life: bool) -> Briefer:
    if life:
        view = LifeView.build("region", as_of=AS_OF)
        return Briefer.for_view(graph, view, TITLES, schema_types=TYPES, allowed_types=TYPES, labels=LABELS)
    return Briefer(
        graph=graph,
        lex=briefing.Lexicon.build(TITLES),
        schema_types=TYPES,
        allowed_types=TYPES,
        labels=LABELS,
    )


def _no_fields(ids: list[str]) -> dict[str, dict[str, object]]:
    return {i: {} for i in ids}


def _stored(a: str, b: str) -> tuple[str, str, str]:
    """The one stored link between ``a`` and ``b`` in ``LINKS``, in its own direction."""
    (found,) = [e for e in LINKS if {e[0], e[2]} == {a, b}]
    return found


@pytest.mark.parametrize("life", [False, True], ids=["plain", "view"])
@pytest.mark.parametrize("ask", ASKS, ids=[f"{a.key}-{a.question}" for a in ASKS])
def test_a_count_shows_every_item_it_lists_and_the_links_that_put_it_there(
    graph: RegionGraph, ask: Ask, life: bool
) -> None:
    b = _briefer(graph, life).brief(ask.question, keys=[ask.key], fields=_no_fields)
    assert b.shape == "count"
    names = [briefing.bare(n) for n in ask.listed]
    assert b.text.endswith(f": {', '.join(names)}."), b.text
    assert b.nodes == [ask.key, *ask.listed]  # the last one too: it ends the sentence
    assert b.edges == [_stored(ask.key, n) for n in ask.listed]
    assert not set(ask.near) & set(b.nodes)


@pytest.mark.parametrize("life", [False, True], ids=["plain", "view"])
def test_an_item_past_the_list_is_counted_but_neither_shown_nor_linked(life: bool) -> None:
    many = [f"Ticket:BIG-{n}" for n in range(1, briefing.MAX_COUNT_LIST + 4)]
    links = [(t, "IN_PROJECT", "Project:BIG") for t in many]
    titles = {n: f"{_label(n)} {i}" for i, n in enumerate(["Project:BIG", *many])}
    g = RegionGraph.build(sorted(titles), _label, links, lambda *_: True)
    if life:
        view = LifeView.build("region", as_of=AS_OF)
        briefer = Briefer.for_view(g, view, titles, schema_types=TYPES, allowed_types=TYPES, labels=LABELS)
    else:
        briefer = Briefer(g, briefing.Lexicon.build(titles), TYPES, TYPES, LABELS)
    b = briefer.brief("How many tickets?", keys=["Project:BIG"], fields=_no_fields)
    listed = many[: briefing.MAX_COUNT_LIST]
    assert b.text.endswith(f"BIG-{briefing.MAX_COUNT_LIST}, and 3 more."), b.text
    assert b.nodes == ["Project:BIG", *listed]
    assert b.edges == [(t, "IN_PROJECT", "Project:BIG") for t in listed]


def test_two_anchors_link_each_item_to_both_in_the_order_the_line_lists_them(graph: RegionGraph) -> None:
    links = [*LINKS, ("Ticket:OPS-225", "REFERENCES", "Doc:docs/a.md")]
    g = RegionGraph.build(sorted(TITLES), _label, links, lambda *_: True)
    b = _briefer(g, False).brief(
        "How many tickets?", keys=["Project:OPS", "Doc:docs/a.md"], fields=_no_fields
    )
    assert b.text.endswith(": OPS-225."), b.text
    assert b.nodes == ["Project:OPS", "Doc:docs/a.md", "Ticket:OPS-225"]
    # The doc links to the ticket both ways (one link each way): both are what the count read.
    assert b.edges == [
        ("Ticket:OPS-225", "IN_PROJECT", "Project:OPS"),
        ("Doc:docs/a.md", "REFERENCES", "Ticket:OPS-225"),
        ("Ticket:OPS-225", "REFERENCES", "Doc:docs/a.md"),
    ]


# 3. Through the walker: the answer tool, the receipt, why and the ratchet ------------------------------

# 31 tickets OPS-1..OPS-31 and three more of ana's; a project count lists 30 and says "and 4 more".
# QRY-1, in the other project, is the one a lifecycle view marks outdated: no count here reaches it.
OPS = [*range(1, 32), 95, 100, 225]
ANA = ("Ticket:OPS-95", "Ticket:OPS-100", "Ticket:OPS-225")


@pytest.fixture(scope="module")
def world(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("count-cite") / "w.rl"
    schema = test_schema()
    with Store.create(path, schema, HashEmbedder(DIMS), store_id="count-cite") as store:
        store.add_nodes(
            "Project",
            [
                {"key": "OPS", "name": "Operations", "summary": "Runs the platform."},
                {"key": "QRY", "name": "Query", "summary": "The query engine."},
            ],
        )
        store.add_nodes(
            "Person",
            [
                {"handle": "ana", "name": "Ana Reyes", "role": "human"},
                {"handle": "kofi", "name": "Kofi Brandt", "role": "human"},
            ],
        )
        store.add_nodes(
            "Ticket",
            [
                {
                    "key": f"OPS-{n}",
                    "title": f"Operations task number {n}",
                    "body": "Routine work.",
                    "status": "open",
                    "priority": "high" if f"Ticket:OPS-{n}" in ANA[1:] else "low",
                }
                for n in OPS
            ]
            + [
                {
                    "key": "QRY-1",
                    "title": "Old query plan",
                    "body": "Gone.",
                    "status": "open",
                    "priority": "low",
                }
            ],
        )
        store.add_edges(
            "IN_PROJECT",
            [*((f"Ticket:OPS-{n}", "Project:OPS") for n in OPS), ("Ticket:QRY-1", "Project:QRY")],
        )
        store.add_edges("ASSIGNED_TO", [*((t, "Person:ana") for t in ANA), ("Ticket:OPS-1", "Person:kofi")])
        store.add_edges("REPORTED_BY", [("Ticket:OPS-1", "Person:kofi"), ("Ticket:OPS-2", "Person:kofi")])
        compiled = compile_scope(Scope.load(SCOPES / "open.toml"), schema)
        region.write(store, compiled, region.compute(store, compiled))
    return path


@dataclass
class Agent:
    ew: Edgewise
    home: Home
    grant: Grant


@pytest.fixture(params=[False, True], ids=["plain", "view"])
def agent(
    request: pytest.FixtureRequest, world: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Agent]:
    """A walker with brief calls on the open scope, without a lifecycle view and with one (QRY-1 marked
    outdated, so the view is not empty); under the view every brief goes through ``_done_life`` (checked
    as the fixture closes)."""
    life: bool = request.param
    calls = {"life": 0}
    done_life = briefing._done_life

    def spy(*args: Any, **kw: Any) -> Brief:
        calls["life"] += 1
        return done_life(*args, **kw)

    monkeypatch.setattr(briefing, "_done_life", spy)
    home = Home(tmp_path / "home")
    grant = grant_for_store(
        home, world, agent="counter", scope_path=SCOPES / "open.toml", ttl_seconds=600, brief=True
    )
    options = {"as_of": AS_OF} if life else {}
    if life:
        with Store.open(world, read_only=True) as st:
            lifecycle.mark(home, st.meta.store_id, "Ticket:QRY-1", "status", "outdated", at="2026-11-12")
    with Edgewise.open(world, grant=grant, home=home, **options) as ew:
        yield Agent(ew, home, grant)
    assert (calls["life"] > 0) == life


def _receipts(home: Home, tool: str) -> list[dict[str, Any]]:
    out = []
    for line in home.audit_path.read_text().splitlines():
        rec = json.loads(line)
        if rec.get("decision") == "RESULT" and rec.get("tool_name") == tool:
            out.append(json.loads(rec["args_digest"]))
    return out


def test_the_last_item_of_a_count_can_be_cited_through_the_answer_tool(agent: Agent) -> None:
    ew = agent.ew
    s = ew.start(client="count")
    b = ew.brief("How many tickets is ana assigned to?", keys=["Person:ana"], session=s)
    assert b.shape == "count"
    assert b.text.splitlines()[-1].endswith(": OPS-95, OPS-100, OPS-225."), b.text
    assert [n.id for n in b.nodes] == ["Person:ana", *ANA]
    done = ew.answer("Ana has three tickets; the last is OPS-225.", ["OPS-225"], session=s)
    assert done.cites == ["Ticket:OPS-225"]
    for cite in ANA:  # every item, by its full id too (an answer ends its question: one each)
        s = ew.start(client="count")
        ew.brief("How many tickets is ana assigned to?", keys=["Person:ana"], session=s)
        assert ew.answer("Listed.", [cite], session=s).cites == [cite]


def test_an_id_the_text_does_not_hold_still_cannot_be_cited(agent: Agent) -> None:
    ew = agent.ew
    s = ew.start(client="count")
    b = ew.brief("How many tickets?", keys=["Project:OPS"], session=s)
    assert b.text.splitlines()[-1].endswith(", OPS-30, and 4 more."), b.text
    assert [n.id for n in b.nodes] == ["Project:OPS", *(f"Ticket:OPS-{n}" for n in range(1, 31))]
    # Counted but not listed, a member the brief never named, a key's prefix, a cite with the period on.
    for cite in ("OPS-31", "OPS-225", "Ticket:OPS-95", "Person:ana", "OPS-3.", "OPS-", "OPS-30."):
        with pytest.raises(EdgewiseError, match=re.escape(f"{cite!r} was not")):
            ew.answer("Guessing.", [cite], session=s)
    # A refused cite leaves the question open: the last listed item is still citable in it.
    assert ew.answer("The thirtieth.", ["OPS-30"], session=s).cites == ["Ticket:OPS-30"]


def test_a_shorter_key_inside_a_listed_one_is_not_citable(agent: Agent) -> None:
    ew = agent.ew
    s = ew.start(client="count")
    ew.brief("How many tickets is ana assigned to?", keys=["Person:ana"], session=s)
    for cite in ("OPS-22", "OPS-10", "OPS-9", "OPS-2"):  # members, inside OPS-225, OPS-100 and OPS-95
        with pytest.raises(EdgewiseError, match=re.escape(f"{cite!r} was not")):
            ew.answer("Guessing.", [cite], session=s)


def test_the_receipt_names_the_links_the_count_used_as_stored(agent: Agent) -> None:
    ew = agent.ew
    ew.brief("How many tickets is ana assigned to?", keys=["Person:ana"], session=ew.start(client="count"))
    ew.brief("How many tickets?", keys=["Project:OPS"], session=ew.start(client="count"))
    ew.brief(
        'How many tickets with "high"?', keys=["Person:ana", "Project:OPS"], session=ew.start(client="count")
    )
    ana, project, both = _receipts(agent.home, "brief")
    assert ana["edges"] == [[t, "ASSIGNED_TO", "Person:ana"] for t in ANA]
    assert ana["nodes"] == ["Person:ana", *ANA]
    listed = [f"Ticket:OPS-{n}" for n in range(1, 31)]
    assert project["edges"] == [[t, "IN_PROJECT", "Project:OPS"] for t in listed]  # none past the list
    assert both["edges"] == [
        edge for t in ANA[1:] for edge in ([t, "ASSIGNED_TO", "Person:ana"], [t, "IN_PROJECT", "Project:OPS"])
    ]


def test_every_link_the_count_accepts_is_named_and_a_named_type_keeps_only_its_own(agent: Agent) -> None:
    ew = agent.ew
    any_link = ew.brief("How many tickets?", keys=["Person:kofi"], session=ew.start(client="count"))
    assert any_link.text.splitlines()[-1].endswith(": OPS-1, OPS-2."), any_link.text
    assert any_link.edges == [
        ("Ticket:OPS-1", "ASSIGNED_TO", "Person:kofi"),
        ("Ticket:OPS-1", "REPORTED_BY", "Person:kofi"),
        ("Ticket:OPS-2", "REPORTED_BY", "Person:kofi"),
    ]
    typed = ew.brief(
        "How many tickets?", keys=["Person:kofi"], types=["ASSIGNED_TO"], session=ew.start(client="count")
    )
    assert typed.text.splitlines()[-1].endswith("by ASSIGNED_TO: OPS-1."), typed.text
    assert typed.edges == [("Ticket:OPS-1", "ASSIGNED_TO", "Person:kofi")]
    assert [r["edges"] for r in _receipts(agent.home, "brief")] == [
        [list(e) for e in any_link.edges],
        [list(e) for e in typed.edges],
    ]


def test_an_answer_on_a_count_keeps_the_link_as_its_provenance_and_why_finds_it_holds(agent: Agent) -> None:
    ew = agent.ew
    s = ew.start(client="count")
    ew.brief("How many tickets is ana assigned to?", keys=["Person:ana"], session=s)
    done = ew.answer("OPS-225 is ana's.", ["Person:ana", "OPS-225"], session=s)
    assert done.path.edges == [("Ticket:OPS-225", "ASSIGNED_TO", "Person:ana")]
    seen = ew.why(done.answer_id)
    assert seen.path.edges == [("Ticket:OPS-225", "ASSIGNED_TO", "Person:ana")]
    assert seen.message is None or "no longer hold" not in seen.message


def test_the_ratchet_sees_the_links_an_agent_that_only_counts_used(agent: Agent, world: Path) -> None:
    ew = agent.ew
    ew.brief("How many tickets is ana assigned to?", keys=["Person:ana"], session=ew.start(client="count"))
    ledger.sync(agent.home, [world])
    found = ratchet.calls(ledger.default_path(agent.home), agent.grant, datetime.now(UTC) - timedelta(days=1))
    (call,) = [c for c in found if c.tool == "brief"]
    assert call.edges == tuple((t, "ASSIGNED_TO", "Person:ana") for t in ANA)
    with Store.open(world, read_only=True) as st:
        compiled = compile_scope(Scope.load(SCOPES / "open.toml"), st.schema)
        use = ratchet.used(found, compiled, region.compute(st, compiled))
    assert {t for t, _ in use.links} == {"ASSIGNED_TO"}
    assert use.shown == {"Person:ana", *ANA}
