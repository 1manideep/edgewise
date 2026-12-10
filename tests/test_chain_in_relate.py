"""Chains computed in Relate (``brief_chain.chains_in``, ``query.chain``): a question that asks for the
whole chain ("directly or indirectly", "all the way", "transitively", "ultimately") gets it, walked by one
bounded quantified path pattern inside the region in Relate, and checked again link by link against the
region graph in memory.

- The gate and the statement: the words read, the fixed text of the statement, and every identifier it
  refuses.
- Golden briefs on world v2 (``v2_built``, whose Cypher answers are the real store's) under the crew and
  the open regions, with the statement among those Relate ran on the store.
- Equality: for every member of both regions and every type that joins a kind to itself, both ways, the
  walk read through Relate is the walk the region graph alone gives.
- The fence, with planted Leadership tickets: in the middle of a chain and at its end. Neither is ever told
  on the crew side, nor in Relate's rows for it; the brief is the one the unplanted world gives, byte for
  byte. Each check alone keeps it so. A member the walker holds back (withdrawn by the sync, or outdated
  under the lifecycle) is never told, though Relate's rows step on it.
"""

from __future__ import annotations

import shutil
from collections.abc import Iterator, Sequence
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from edgewise import Edgewise, HashEmbedder, Home, Store, brief_chain, grant_for_store, query, read_receipts
from edgewise.grants import Gate, load_agent
from edgewise.prebrief import brief_once
from edgewise.query import QueryError
from edgewise.runner.brief import SCOPE_FILES, SIDES, Statement, recording
from edgewise.scope import Scope, compile_scope
from tests.conftest import DIMS, v2_schema
from tests.test_brief_chain import graph, names, supersede

STEPS = brief_chain.END_STEPS + 1  # the links the statement is written for

# The gate ------------------------------------------------------------------------------------------------


def test_the_words_that_ask_for_the_whole_chain() -> None:
    asks = brief_chain.asks_for_end
    for q in (
        "which tickets block hlp-222 directly or indirectly?",
        "what ultimately blocks qry-49?",
        "which tickets block lnt-205 transitively?",
        "what are the transitive blockers of lnt-205?",
        "which tickets are indirect blockers of hlp-222?",
        "what does qry-113 block, all the way down?",
        "show the whole chain of blockers of hlp-222",
        "and the full chains?",
    ):
        assert asks(q), q
    for q in (
        "which tickets block hlp-222?",  # the next link
        "which tickets block hlp-222 directly?",
        "which ticket blocks hlp-222 now?",
        "which tickets still block hlp-222?",
        "which ticket is the current blocker of hlp-222?",
        "following the chain of replacing rules from r-3, where does it end?",  # "chain" alone
        "is there a chain of blockers?",
        "we tried all the ways we know",  # words read whole
        "the ultimatelyish rule",
    ):
        assert not asks(q), q


# The statement --------------------------------------------------------------------------------------------

CREW = SCOPE_FILES["scoped"]


def _scope(text: str | None = None) -> Any:
    return compile_scope(Scope.from_toml(text or CREW.read_text()), v2_schema())


def test_the_statement_is_fixed_code_with_the_region_joined_at_every_step() -> None:
    s = _scope()
    assert query.chain(s, "Ticket", "BLOCKS", True, STEPS) == (
        "MATCH (g:EwRegion {id: $rid}) MATCH (s:Ticket {_id: $id}) WHERE (g)-[:SEES]->(s) "
        "MATCH p = (s) ((a)<-[:BLOCKS]-(b) WHERE (b:Ticket) AND (g)-[:SEES]->(b)){1,13} (e) "
        "RETURN [n IN nodes(p) | n._id] AS chain LIMIT $limit"
    )
    assert "((a)-[:BLOCKS]->(b) WHERE (b:Ticket) AND" in query.chain(s, "Ticket", "BLOCKS", False, STEPS)
    assert "(b:Decision) AND" in query.chain(s, "Decision", "SUPERSEDES", True, 3)


def test_the_statement_refuses_what_the_scope_does_not_allow() -> None:
    s = _scope()
    for label, rel, links in (
        ("Ticket", "NOT_A_TYPE", STEPS),
        ("Ticket) DETACH DELETE (s", "BLOCKS", STEPS),
        ("Ticket", "BLOCKS]->() MATCH (x", STEPS),
        ("Secret", "BLOCKS", STEPS),
        ("Person", "BLOCKS", STEPS),  # BLOCKS never leaves a person
        ("Ticket", "BLOCKS", 0),
        ("Ticket", "BLOCKS", query.MAX_CHAIN_LINKS + 1),
        ("Ticket", "BLOCKS", True),
    ):
        with pytest.raises(QueryError):
            query.chain(s, label, rel, True, links)  # type: ignore[arg-type]
    # The scope's per-type rule: BLOCKS allowed out only is never walked back, nor a type it leaves out.
    out_only = _scope(CREW.read_text().replace('BLOCKS      = "both"', 'BLOCKS      = "out"'))
    assert query.chain(out_only, "Ticket", "BLOCKS", False, STEPS)
    with pytest.raises(QueryError):
        query.chain(out_only, "Ticket", "BLOCKS", True, STEPS)
    without = _scope(CREW.read_text().replace('BLOCKS      = "both"\n', ""))
    with pytest.raises(QueryError):
        query.chain(without, "Ticket", "BLOCKS", False, STEPS)


# The walk on Relate's links, on small graphs --------------------------------------------------------------


@dataclass
class Fake:
    """Relate as ``chain_to_end`` asks it: canned rows, and the ids the second check was asked about."""

    rows: list[list[str]]
    members: frozenset[str]
    asked: list[tuple[str, str, str, bool, int, int]]
    checked: list[str]

    def query(self) -> brief_chain.ChainQuery:
        def run(label: str, node_id: str, t: str, back: bool, links: int, limit: int) -> list[list[str]]:
            self.asked.append((label, node_id, t, back, links, limit))
            return self.rows[:limit]

        def member(node_id: str) -> bool:
            self.checked.append(node_id)
            return node_id in self.members

        return brief_chain.ChainQuery(run, member)


def _fake(rows: Sequence[Sequence[int]], members: Sequence[int]) -> Fake:
    return Fake(
        [[f"ADR:ADR-{n}" for n in r] for r in rows], frozenset(f"ADR:ADR-{n}" for n in members), [], []
    )


def _walk(g: Any, fake: Fake | None, start: int = 1) -> brief_chain.Walk | None:
    with brief_chain.chains_in(fake.query() if fake else None):
        return brief_chain.chain_to_end(g, g.index[f"ADR:ADR-{start}"], "SUPERSEDES", True, lambda n: True)


def _chains(g: Any, w: brief_chain.Walk | None) -> list[list[str]] | None:
    return None if w is None else [[g.ids[n] for n in nodes] for nodes, _ in w.paths]


def test_relate_is_asked_once_for_the_bounded_chain_and_its_links_are_the_walk() -> None:
    g = graph(supersede([(2, 1), (3, 2), (4, 3)]))
    fake = _fake([[1, 2], [1, 2, 3], [1, 2, 3, 4]], [1, 2, 3, 4])
    assert _walk(g, fake) == _walk(g, None)
    assert fake.asked == [("ADR", "ADR:ADR-1", "SUPERSEDES", True, STEPS, brief_chain.CHAIN_ROWS)]
    assert sorted(fake.checked) == ["ADR:ADR-1", "ADR:ADR-2", "ADR:ADR-3", "ADR:ADR-4"]  # each id once
    assert _walk(g, None, 4) is None  # nothing supersedes ADR-4: Relate is not asked
    fake.asked.clear()
    assert _walk(g, fake, 4) is None
    assert fake.asked == []


def test_a_link_is_followed_only_when_relate_and_the_region_graph_both_hold_it() -> None:
    g = graph(supersede([(2, 1), (3, 2), (4, 3)]))
    # Relate's rows stop at ADR-3: the region graph's ADR-3 <- ADR-4 is not followed.
    short = _chains(g, _walk(g, _fake([[1, 2], [1, 2, 3]], [1, 2, 3, 4])))
    assert short == [["ADR:ADR-1", "ADR:ADR-2", "ADR:ADR-3"]]
    # Relate steps along a link the region graph lacks (ADR-3 <- ADR-9): it is not followed either.
    more = _chains(g, _walk(g, _fake([[1, 2], [1, 2, 3], [1, 2, 3, 9]], [1, 2, 3, 4, 9])))
    assert more == [["ADR:ADR-1", "ADR:ADR-2", "ADR:ADR-3"]]
    # No row starts at the anchor's next item: no chain.
    assert _walk(g, _fake([[5, 2]], [1, 2, 3, 4, 5])) is None


def test_a_row_is_read_up_to_its_first_id_the_second_check_refuses() -> None:
    g = graph(supersede([(2, 1), (3, 2), (4, 3)]))
    fake = _fake([[1, 2], [1, 2, 3], [1, 2, 3, 4]], [1, 2, 4])  # ADR-3 fails the second check
    assert _chains(g, _walk(g, fake)) == [["ADR:ADR-1", "ADR:ADR-2"]]
    assert fake.checked.count("ADR:ADR-3") == 1


def test_rows_that_reach_the_limit_branch_more_than_a_brief_tells() -> None:
    g = graph(supersede([(2, 1), (3, 2)]))
    rows = [[1, 2], [1, 2, 3]] + [[1, 2, 3]] * brief_chain.CHAIN_ROWS
    assert _walk(g, _fake(rows, [1, 2, 3])) is None
    assert _walk(g, _fake(rows[: brief_chain.CHAIN_ROWS - 1], [1, 2, 3])) == _walk(g, None)


def test_without_chains_in_nothing_is_asked() -> None:
    g = graph(supersede([(2, 1), (3, 2)]))
    fake = _fake([], [1, 2, 3])
    with brief_chain.chains_in(fake.query()), brief_chain.chains_in(None):
        walk = brief_chain.chain_to_end(g, g.index["ADR:ADR-1"], "SUPERSEDES", True, lambda n: True)
    assert fake.asked == []
    assert _chains(g, walk) == [["ADR:ADR-1", "ADR:ADR-2", "ADR:ADR-3"]]


# World v2 --------------------------------------------------------------------------------------------------


@dataclass
class World:
    path: Path
    home: Home
    ews: dict[str, Edgewise]

    def brief(self, side: str, question: str) -> tuple[str, list[Statement]]:
        ew = self.ews[side]
        with recording(ew.store) as seen:
            text = brief_once(ew, question).text
        return text, seen


def _walkers(path: Path, home: Home, stack: ExitStack, agents: str = "chain") -> dict[str, Edgewise]:
    """Both sides' walkers on one read-only store: the crew region and the open one, as the live service
    serves them."""
    grants = {
        side: grant_for_store(
            home, path, agent=f"{agents}-{side}", scope_path=SCOPE_FILES[side], ttl_seconds=3600, brief=True
        )
        for side in SIDES
    }
    st = Store.open(path, read_only=True)
    stack.callback(st.close)
    out: dict[str, Edgewise] = {}
    for side, g in grants.items():
        gate = Gate(home, g, load_agent(home, g.agent), str(st.meta.store_id))
        out[side] = Edgewise(st, gate, HashEmbedder(DIMS))
        stack.callback(out[side].close)
    return out


@pytest.fixture(scope="module")
def v2(v2_built: Path, tmp_path_factory: pytest.TempPathFactory) -> Iterator[World]:
    folder = tmp_path_factory.mktemp("chain-v2")
    path = folder / "demo-v2.rl"
    shutil.copyfile(v2_built, path)
    home = Home(folder / "home")
    with ExitStack() as stack:
        yield World(path, home, _walkers(path, home, stack))
    shutil.rmtree(folder, ignore_errors=True)


HLP_222 = "Which tickets block HLP-222 directly or indirectly?"
QRY_113 = "What does QRY-113 block, all the way down?"
LNT_205 = "Which tickets block LNT-205 transitively?"
QRY_49 = "What ultimately blocks QRY-49?"
D_126 = "Which decision ultimately supersedes D-126?"

GOLDEN: dict[str, list[str]] = {
    HLP_222: [
        "HLP-222 (Ticket: Status page shows the old version · backlog) <-BLOCKS- HLP-32 (Ticket: Status "
        "page assigns the wrong agent · in review) <-BLOCKS- HLP-234 <-BLOCKS- HLP-1 (Ticket: Status page "
        "goes to the wrong address · cancelled)",
        "HLP-222 <-BLOCKS- HLP-32 <-BLOCKS- HLP-234 <-BLOCKS- HLP-64 (Ticket: Translated article breaks on "
        "empty results · open)",
        "HLP-222 <-BLOCKS- HLP-79 (Ticket: Status page has broken images · open) <-BLOCKS- HLP-173 "
        "<-BLOCKS- HLP-180 <-BLOCKS- HLP-192 (Ticket: Article feedback shows English to everyone · open)",
        "HLP-222 <-BLOCKS- HLP-79 <-BLOCKS- HLP-173 <-BLOCKS- HLP-208 (Ticket: Reply macro breaks on empty "
        "results · done)",
        "HLP-1 is cancelled, so it no longer blocks HLP-234.",
        "HLP-180 is done, so it no longer blocks HLP-173.",
        "HLP-208 is done, so it no longer blocks HLP-173.",
        "Nothing in this region -BLOCKS-> HLP-1, HLP-64, HLP-192 or HLP-208: the chain from HLP-222 ends at "
        "each.",
        "HLP-222 -BLOCKS-> HLP-191 (Ticket: Search bar shows English to everyone · in review)",
    ],
    QRY_113: [
        "Nothing -BLOCKS-> QRY-113 (Ticket: Export worker fails for names with commas · in review) in this "
        "region.",
        "QRY-113 -BLOCKS-> QRY-221 (Ticket: Job queue cuts off long names · in review) -BLOCKS-> QRY-25 "
        "-BLOCKS-> QRY-44 -BLOCKS-> QRY-170 -BLOCKS-> QRY-201 -BLOCKS-> QRY-90 (Ticket: CSV export fails "
        "for names with commas · done)",
        "QRY-201 is done, so it no longer blocks QRY-90.",
        "QRY-90 -BLOCKS-> nothing in this region: the chain from QRY-113 ends at QRY-90.",
    ],
    LNT_205: [
        "LNT-205 (Ticket: Photo upload breaks on empty results · cancelled) -BLOCKS-> nothing in this "
        "region.",
        "LNT-205 <-BLOCKS- LNT-185 (Ticket: Offline cache shows a blank page offline · backlog) <-BLOCKS- "
        "LNT-197 <-BLOCKS- LNT-199 <-BLOCKS- LNT-101 <-BLOCKS- LNT-184 <-BLOCKS- LNT-227 (Ticket: Deep link "
        "breaks on empty results · cancelled)",
        "LNT-205 <-BLOCKS- LNT-185 <-BLOCKS- LNT-197 <-BLOCKS- LNT-199 <-BLOCKS- LNT-101 <-BLOCKS- LNT-184 "
        "<-BLOCKS- LNT-236 <-BLOCKS- LNT-19 (Ticket: Deep link ignores the system font size · in progress)",
        "LNT-227 is cancelled, so it no longer blocks LNT-184.",
        "Nothing in this region -BLOCKS-> LNT-19 or LNT-227: the chain from LNT-205 ends at each.",
    ],
    QRY_49: [
        "QRY-49 (Ticket: Report filter loses the column order · done) <-BLOCKS- QRY-112 (Ticket: Audit log "
        "export ignores the date filter · backlog) <-BLOCKS- QRY-45 (Ticket: Job queue is slow for large "
        "accounts · in progress)",
        "QRY-49 <-BLOCKS- TLY-7 (Ticket: Payment retry is late by a day · done) <-BLOCKS- TLY-208 <-BLOCKS- "
        "TLY-205 <-BLOCKS- TLY-131 (Ticket: Dunning email skips zero amounts · done)",
        "TLY-7 is done, so it no longer blocks QRY-49.",
        "TLY-208 is done, so it no longer blocks TLY-7.",
        "TLY-205 is cancelled, so it no longer blocks TLY-208.",
        "TLY-131 is done, so it no longer blocks TLY-205.",
        "Nothing in this region -BLOCKS-> QRY-45 or TLY-131: the chain from QRY-49 ends at each.",
        "QRY-49 -BLOCKS-> QRY-234 (Ticket: Audit log export goes to the wrong address · done)",
        "QRY-49 is done, so it no longer blocks QRY-234.",
    ],
    D_126: [
        "D-126 (Decision: For the worker pool, we measure it for a week before...) -SUPERSEDES-> nothing in "
        "this region.",
        "D-126 <-SUPERSEDES- D-142 (Decision: For the worker pool, we turn it off for the largest a...) "
        "<-SUPERSEDES- D-172 <-SUPERSEDES- D-202 (Decision: For the worker pool, we measure it for a week "
        "before...)",
        "Nothing in this region -SUPERSEDES-> D-202: the chain from D-126 ends at D-202.",
    ],
}
# The chain each golden question asks Relate for: the anchor, the type, and the way.
ASKED = {
    HLP_222: ("Ticket", "Ticket:HLP-222", "BLOCKS", True),
    QRY_113: ("Ticket", "Ticket:QRY-113", "BLOCKS", False),
    LNT_205: ("Ticket", "Ticket:LNT-205", "BLOCKS", True),
    QRY_49: ("Ticket", "Ticket:QRY-49", "BLOCKS", True),
    D_126: ("Decision", "Decision:D-126", "SUPERSEDES", True),
}


def _qpp(ew: Edgewise, question: str) -> str:
    label, _, t, back = ASKED[question]
    return query.chain(ew.scope, label, t, back, STEPS)


@pytest.mark.parametrize("question", list(GOLDEN))
def test_the_chain_is_walked_in_relate_and_told_whole(v2: World, question: str) -> None:
    text, seen = v2.brief("scoped", question)
    assert text.splitlines() == GOLDEN[question]
    ran = [(s.statement, s.params, s.on) for s in seen]
    assert (_qpp(v2.ews["scoped"], question), ("id", "limit", "rid"), "store") in ran
    assert "LDR-" not in text


def test_the_judges_question_holds_the_whole_chain_to_hlp_1(v2: World) -> None:
    text, _ = v2.brief("scoped", HLP_222)
    # HLP-1 -BLOCKS-> HLP-234 -BLOCKS-> HLP-32 -BLOCKS-> HLP-222, told from HLP-222.
    assert GOLDEN[HLP_222][0] in text.splitlines()
    rows = v2.ews["scoped"]._chain_rows("Ticket", "Ticket:HLP-222", "BLOCKS", True, STEPS, 100)
    assert ["Ticket:HLP-222", "Ticket:HLP-32", "Ticket:HLP-234", "Ticket:HLP-1"] in rows
    assert len(rows) == 9


def test_the_open_side_differs_only_by_the_leadership_ticket(v2: World) -> None:
    """On the real data LDR-13 (Leadership, outside the crew region) blocks QRY-49: the open region holds it,
    so its chain ends there too; the crew side's rows never hold it."""
    opened, seen = v2.brief("open", QRY_49)
    assert opened.splitlines() == [
        "QRY-49 (Ticket: Report filter loses the column order · done) <-BLOCKS- LDR-13 (Ticket: Budget "
        "sign-off for the report filter work in Exports... · done)",
        "QRY-49 <-BLOCKS- QRY-112 (Ticket: Audit log export ignores the date filter · backlog) <-BLOCKS- "
        "QRY-45 (Ticket: Job queue is slow for large accounts · in progress)",
        GOLDEN[QRY_49][1],
        "LDR-13 is done, so it no longer blocks QRY-49.",
        *GOLDEN[QRY_49][2:6],
        "Nothing in this region -BLOCKS-> LDR-13, QRY-45 or TLY-131: the chain from QRY-49 ends at each.",
        *GOLDEN[QRY_49][7:9],
    ]
    assert _qpp(v2.ews["open"], QRY_49) in [s.statement for s in seen if s.on == "store"]
    crew = v2.ews["scoped"]._chain_rows("Ticket", "Ticket:QRY-49", "BLOCKS", True, STEPS, 100)
    every = v2.ews["open"]._chain_rows("Ticket", "Ticket:QRY-49", "BLOCKS", True, STEPS, 100)
    assert ["Ticket:QRY-49", "Ticket:LDR-13"] in every
    assert not any(n.startswith("Ticket:LDR-") for row in crew for n in row)
    assert sorted(crew) == sorted(r for r in every if "Ticket:LDR-13" not in r)


def _same_kind(ew: Edgewise) -> list[tuple[str, str]]:
    """Every (type, label) where the world's schema joins the label to itself and the scope allows both."""
    rels = ew.store.schema.relationships
    return sorted(
        (t, label)
        for t, spec in rels.items()
        if t in ew.scope.all_types
        for label in sorted(set(spec.from_) & set(spec.to))
        if label in ew.scope.labels
    )


# Counted on world v2 (Dec 10): anchors with a link of such a type, walked that way, to an item of their
# own kind (the anchors Relate is asked about), the walks told, and the webs (more than END_PATHS chains),
# per side.
COUNTS = {"scoped": (3636, 3571, 65), "open": (3834, 3767, 67)}


@pytest.mark.parametrize("side", SIDES)
def test_relate_and_the_region_graph_give_the_same_walk_everywhere(v2: World, side: str) -> None:
    ew = v2.ews[side]
    g = ew._region_graph()
    sizes: list[int] = []

    def run(label: str, node_id: str, t: str, back: bool, links: int, limit: int) -> list[list[str]]:
        rows = ew._chain_rows(label, node_id, t, back, links, limit)
        sizes.append(len(rows))
        return rows

    ask = brief_chain.ChainQuery(run, ew._member)
    kinds = _same_kind(ew)
    assert kinds == [
        ("BLOCKS", "Ticket"),
        ("DUPLICATES", "Ticket"),
        ("REFERENCES", "Doc"),
        ("RELATES_TO", "Ticket"),
        ("SUPERSEDES", "Decision"),
    ]
    asked = walks = webs = 0
    differ: list[tuple[str, str, bool]] = []
    for t, label in kinds:
        for s, lab in enumerate(g.labels):
            if lab != label:
                continue
            for back in (False, True):
                if not any(e.type == t and e.back == back and g.labels[e.to] == label for e in g.adj[s]):
                    continue
                asked += 1

                def is_kind(n: int, label: str = label) -> bool:
                    return g.labels[n] == label

                alone = brief_chain.chain_to_end(g, s, t, back, is_kind)
                with brief_chain.chains_in(ask):
                    relayed = brief_chain.chain_to_end(g, s, t, back, is_kind)
                walks += alone is not None
                webs += alone is None
                if relayed != alone:
                    differ.append((g.ids[s], t, back))
    assert differ == []
    assert (asked, walks, webs) == COUNTS[side]
    assert len(sizes) == asked
    assert max(sizes) < brief_chain.CHAIN_ROWS  # no rows were cut off
    assert ew._guard_drops == 0


# The fence, with planted Leadership tickets -------------------------------------------------------------

# LDR-900 sits in the middle of a chain between two crew tickets (QRY-113 -BLOCKS-> LDR-900 -BLOCKS-> HLP-1),
# and LDR-901 ends one (LDR-901 -BLOCKS-> TLY-131). Both are Leadership tickets, so the crew region leaves
# them out, as it leaves out LDR-13.
PLANTED = {
    "Ticket:LDR-900": ("Ticket:QRY-113", "Ticket:HLP-1"),
    "Ticket:LDR-901": (None, "Ticket:TLY-131"),
}


def _plant(path: Path) -> None:
    with Store.open(path, read_only=False) as st:
        for node_id, (before, after) in PLANTED.items():
            assert not st.run("MATCH (n:Ticket {_id: $id}) RETURN n._id AS id", {"id": node_id})
            key = node_id.split(":", 1)[1]
            st.run(
                # One map, so the copy never holds LDR-13's id: Relate 1.6.0 checks uniqueness after each SET.
                "MATCH (o:Ticket {_id: 'Ticket:LDR-13'}) CREATE (n:Ticket) "
                "SET n = o {.*, _id: $id, key: $key, title: $title}",
                {"id": node_id, "key": key, "title": f"Planted budget hold {key}"},
            )
            st.run(
                "MATCH (n:Ticket {_id: $id}) MATCH (p:Project {_id: 'Project:LDR'}) "
                "CREATE (n)-[:IN_PROJECT]->(p)",
                {"id": node_id},
            )
            for a, b in ((before, node_id), (node_id, after)):
                if a is not None:
                    st.run(
                        "MATCH (a:Ticket {_id: $a}) MATCH (b:Ticket {_id: $b}) CREATE (a)-[:BLOCKS]->(b)",
                        {"a": a, "b": b},
                    )


@pytest.fixture(scope="module")
def planted(v2_built: Path, tmp_path_factory: pytest.TempPathFactory) -> Iterator[World]:
    folder = tmp_path_factory.mktemp("chain-planted")
    path = folder / "demo-v2.rl"
    shutil.copyfile(v2_built, path)
    _plant(path)
    home = Home(folder / "home")
    with ExitStack() as stack:
        yield World(path, home, _walkers(path, home, stack))
    shutil.rmtree(folder, ignore_errors=True)


FENCED = (HLP_222, QRY_113, QRY_49)


def _leadership(rows: Sequence[Sequence[str]]) -> set[str]:
    return {n for row in rows for n in row if n.startswith("Ticket:LDR-")}


def test_a_planted_ticket_is_never_in_a_crew_chain(planted: World) -> None:
    for q in FENCED:
        text, seen = planted.brief("scoped", q)
        assert text.splitlines() == GOLDEN[q], q  # the brief of the world without them, byte for byte
        assert _qpp(planted.ews["scoped"], q) in [s.statement for s in seen if s.on == "store"]
        _, node_id, t, back = ASKED[q]
        assert not _leadership(planted.ews["scoped"]._chain_rows("Ticket", node_id, t, back, STEPS, 1000))


def test_the_open_side_walks_through_the_planted_tickets(planted: World) -> None:
    """The plants are where the open region's chains go, so the crew test above means something."""
    rows = {q: planted.ews["open"]._chain_rows("Ticket", *ASKED[q][1:], STEPS, 1000) for q in FENCED}
    assert ["Ticket:HLP-222", "Ticket:HLP-32", "Ticket:HLP-234", "Ticket:HLP-1", "Ticket:LDR-900"] in rows[
        HLP_222
    ]
    assert ["Ticket:QRY-113", "Ticket:LDR-900", "Ticket:HLP-1"] in rows[QRY_113]
    assert _leadership(rows[QRY_49]) == {"Ticket:LDR-13", "Ticket:LDR-901"}
    assert planted.brief("open", HLP_222)[0].splitlines() == [
        "HLP-222 (Ticket: Status page shows the old version · backlog) <-BLOCKS- HLP-32 (Ticket: Status "
        "page assigns the wrong agent · in review) <-BLOCKS- HLP-234 <-BLOCKS- HLP-1 <-BLOCKS- LDR-900 "
        "<-BLOCKS- QRY-113 (Ticket: Export worker fails for names with commas · in review)",
        *GOLDEN[HLP_222][1:5],
        "LDR-900 is done, so it no longer blocks HLP-1.",
        *GOLDEN[HLP_222][5:7],
        "Nothing in this region -BLOCKS-> HLP-64, HLP-192, HLP-208 or QRY-113: the chain from HLP-222 ends "
        "at each.",
        GOLDEN[HLP_222][8],
    ]
    assert planted.brief("open", QRY_113)[0].splitlines() == [
        GOLDEN[QRY_113][0],
        "QRY-113 -BLOCKS-> LDR-900 (Ticket: Planted budget hold LDR-900 · done) -BLOCKS-> HLP-1 -BLOCKS-> "
        "HLP-234 -BLOCKS-> HLP-32 -BLOCKS-> HLP-222 -BLOCKS-> HLP-191 (Ticket: Search bar shows English to "
        "everyone · in review)",
        GOLDEN[QRY_113][1],
        "LDR-900 is done, so it no longer blocks HLP-1.",
        "HLP-1 is cancelled, so it no longer blocks HLP-234.",
        GOLDEN[QRY_113][2],
        "HLP-191 and QRY-90 -BLOCKS-> nothing in this region: the chain from QRY-113 ends at each.",
    ]
    assert planted.brief("open", QRY_49)[0].splitlines() == [
        "QRY-49 (Ticket: Report filter loses the column order · done) <-BLOCKS- LDR-13 (Ticket: Budget "
        "sign-off for the report filter work in Exports... · done)",
        "QRY-49 <-BLOCKS- QRY-112 (Ticket: Audit log export ignores the date filter · backlog) <-BLOCKS- "
        "QRY-45 (Ticket: Job queue is slow for large accounts · in progress)",
        "QRY-49 <-BLOCKS- TLY-7 (Ticket: Payment retry is late by a day · done) <-BLOCKS- TLY-208 <-BLOCKS- "
        "TLY-205 <-BLOCKS- TLY-131 <-BLOCKS- LDR-901 (Ticket: Planted budget hold LDR-901 · done)",
        "LDR-13 is done, so it no longer blocks QRY-49.",
        *GOLDEN[QRY_49][2:6],
        "LDR-901 is done, so it no longer blocks TLY-131.",
        "Nothing in this region -BLOCKS-> LDR-13, LDR-901 or QRY-45: the chain from QRY-49 ends at each.",
        *GOLDEN[QRY_49][7:9],
    ]


def _join_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(query, "member", lambda var, label: f"({var}:{label})")
    monkeypatch.setattr(query, "region_match", lambda: "")
    monkeypatch.setattr(query, "in_region", lambda var: "true")


def _member_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(Edgewise, "_member", lambda self, node_id: True)


def _crew_alone(planted: World, tmp_path: Path, question: str) -> tuple[str, list[str], list[Any]]:
    """The crew brief and Relate's rows for ``question`` from a walker of its own, with the receipts of its
    home."""
    home = Home(tmp_path / "home")
    with ExitStack() as stack:
        ew = _walkers(planted.path, home, stack, agents="alone")["scoped"]
        text = brief_once(ew, question).text
        rows = ew._chain_rows("Ticket", *ASKED[question][1:], STEPS, 1000)
    flat = [n for row in rows for n in row]
    return (
        text,
        flat,
        [r for r in read_receipts(home.audit_path) if r.tool == "brief" and r.decision == "RESULT"],
    )


@pytest.mark.parametrize("off", ["join", "member check", "both"])
def test_each_check_alone_keeps_a_chain_inside(
    planted: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, off: str
) -> None:
    if off in ("join", "both"):
        _join_off(monkeypatch)
    if off in ("member check", "both"):
        _member_off(monkeypatch)
    text, rows, receipts = _crew_alone(planted, tmp_path, HLP_222)
    # The told chain is the region graph's: with no check in Relate at all, it still holds no plant.
    assert text.splitlines() == GOLDEN[HLP_222]
    if off == "member check":
        assert "Ticket:LDR-900" not in rows  # the join alone keeps Relate's rows inside
        assert not [r for r in receipts if r.alarm or r.dropped]
    else:
        assert "Ticket:LDR-900" in rows  # without the join, Relate's rows leave the region
    if off == "join":
        # The second check drops the outsider, and the brief's receipt says so.
        assert [(r.alarm, r.dropped > 0) for r in receipts] == [("REGION_GUARD", True)]


def test_a_withdrawn_member_is_never_told_though_relates_rows_step_on_it(
    planted: World, tmp_path: Path
) -> None:
    from edgewise import sync

    home = Home(tmp_path / "home")
    with ExitStack() as stack:
        ew = _walkers(planted.path, home, stack, agents="withdrawn")["scoped"]
        sync._write_withdrawn(home, str(ew.store.meta.store_id), ["Ticket:HLP-234"])
        text = brief_once(ew, HLP_222).text
        rows = ew._chain_rows("Ticket", "Ticket:HLP-222", "BLOCKS", True, STEPS, 1000)
    assert ["Ticket:HLP-222", "Ticket:HLP-32", "Ticket:HLP-234"] in rows
    assert not {"HLP-234", "HLP-1", "HLP-64"} & names(text)
    assert "Nothing in this region -BLOCKS-> HLP-32, HLP-192 or HLP-208" in text
    receipts = [r for r in read_receipts(home.audit_path) if r.tool == "brief" and r.decision == "RESULT"]
    assert receipts
    assert not [r for r in receipts if r.alarm or r.dropped]  # the owner's choice: no alarm


def test_an_outdated_member_is_never_told_though_relates_rows_step_on_it(
    planted: World, tmp_path: Path
) -> None:
    from edgewise import lifecycle

    home = Home(tmp_path / "home")
    with ExitStack() as stack:
        ew = _walkers(planted.path, home, stack, agents="masked")["scoped"]
        lifecycle.mark(home, str(ew.store.meta.store_id), "Ticket:HLP-234", "status", "outdated")
        text = brief_once(ew, HLP_222).text
        rows = ew._chain_rows("Ticket", "Ticket:HLP-222", "BLOCKS", True, STEPS, 1000)
    assert ["Ticket:HLP-222", "Ticket:HLP-32", "Ticket:HLP-234"] in rows
    assert not {"HLP-234", "HLP-1", "HLP-64"} & names(text)
    assert "Nothing in this region -BLOCKS-> HLP-32, HLP-192 or HLP-208" in text
