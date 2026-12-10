"""Long id lists reach Relate in pieces (src/edgewise/idlist.py).

Relate falls off a cliff when an ``IN $ids`` list passes 65,536 ids (60 s for one extra id on a
67,200-member label). These tests hold the helper to its contract, hold the chunked paths to the rows
of the one-statement query, and fail when a new ``IN $`` statement appears that nobody has judged.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from edgewise import Edgewise, Home, Store, idlist, ledger, query
from edgewise.idlist import MAX_IN_LIST, chunks, run_chunked
from edgewise.memory import MemoryReader
from edgewise.region import _present
from tests.test_memory import STORE, T0, grant_for, remember

SRC = Path(__file__).resolve().parents[1] / "src" / "edgewise"


# The helper ---------------------------------------------------------------------------------------------


def test_the_limit_is_far_under_relates_cliff() -> None:
    assert 0 < MAX_IN_LIST <= 10_000 < 65_536


@pytest.mark.parametrize("count", [0, 1, 2, "limit", "limit+1", "3*limit+7"])
def test_chunks_split_at_the_limit_and_keep_order(count: int | str) -> None:
    n = {"limit": MAX_IN_LIST, "limit+1": MAX_IN_LIST + 1, "3*limit+7": 3 * MAX_IN_LIST + 7}.get(count, count)
    assert isinstance(n, int)
    ids = [f"Ticket:{i}" for i in range(n)]
    pieces = [list(p) for p in chunks(ids)]
    assert [x for p in pieces for x in p] == ids
    assert all(len(p) <= MAX_IN_LIST for p in pieces)
    assert len(pieces) == max(1, -(-n // MAX_IN_LIST))  # an empty list is still one (empty) piece
    assert all(pieces[:-1]) is True or n == 0
    assert all(len(p) == MAX_IN_LIST for p in pieces[:-1])


def test_run_chunked_runs_one_statement_per_piece_and_returns_rows_in_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(idlist, "MAX_IN_LIST", 4)
    seen: list[dict[str, object]] = []

    def run(cypher: str, params: dict[str, object]) -> list[dict[str, object]]:
        seen.append(params)
        return [{"id": i, "q": cypher} for i in params["ids"]]  # type: ignore[attr-defined]

    ids = [f"n{i}" for i in range(10)]
    rows = run_chunked(run, "Q", {"rid": "r"}, "ids", ids)
    assert [r["id"] for r in rows] == ids
    assert [len(p["ids"]) for p in seen] == [4, 4, 2]  # type: ignore[arg-type]
    assert all(p["rid"] == "r" for p in seen)  # the other parameters travel with every piece
    seen.clear()
    assert run_chunked(run, "Q", {}, "ids", []) == []
    assert len(seen) == 1  # an empty list still runs once, as before
    seen.clear()
    run_chunked(run, "Q", {}, "ids", ids[:4])
    assert len(seen) == 1  # at the limit: one statement, exactly as before


# Real stores ---------------------------------------------------------------------------------------------


def test_views_through_pieces_equal_the_one_statement_query(
    open_ew: Edgewise, monkeypatch: pytest.MonkeyPatch
) -> None:
    ew = open_ew
    ids = sorted(ew.members)
    assert len(ids) > 12
    whole = ew._views(ids, full=True)
    titles = ew._views(ids, full=False)
    monkeypatch.setattr(idlist, "MAX_IN_LIST", 5)
    pieces = [list(p) for p in chunks(ids)]
    assert len(pieces) > 2
    assert ew._views(ids, full=True) == whole
    assert ew._views(ids, full=False) == titles
    # And against the raw template on the whole list: the same rows, whatever the order.
    by_label: dict[str, list[str]] = {}
    for node_id in ids:
        by_label.setdefault(str(ew.store.schema.label_of(node_id)), []).append(node_id)
    for label, label_ids in by_label.items():
        names = ew.scope.visible_props(label)
        cypher = query.fetch_props(ew.scope, label, names)
        raw = ew._q(cypher, {"ids": label_ids})
        piecewise = run_chunked(ew._q, cypher, {}, "ids", label_ids)
        assert sorted(map(repr, raw)) == sorted(map(repr, piecewise))


def test_goal_scores_through_pieces_equal_the_whole_list(
    open_ew: Edgewise, monkeypatch: pytest.MonkeyPatch
) -> None:
    ew = open_ew
    ids = sorted(ew.members)
    assert len(ids) > 6
    whole = ew._goal_scores("csv export times out", ids)
    monkeypatch.setattr(idlist, "MAX_IN_LIST", 2)
    assert ew._goal_scores("csv export times out", ids) == whole


def test_present_and_homes_through_pieces_equal_the_whole_list(
    store_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with Store.open(store_path, read_only=True) as st:
        ids = sorted(str(r["id"]) for r in st.run("MATCH (n:Ticket) RETURN n._id AS id"))
        assert len(ids) > 3
        wanted = [*ids, "Ticket:NOPE-1", "Ticket:NOPE-2"]
        present, homes = _present(st, wanted), ledger.homes(st, ids)
        assert present == ids
        monkeypatch.setattr(idlist, "MAX_IN_LIST", 2)
        assert _present(st, wanted) == present
        assert ledger.homes(st, ids) == homes


def test_notes_about_through_pieces_are_still_newest_first(
    home: Home, monkeypatch: pytest.MonkeyPatch
) -> None:
    claude = grant_for(home, "claude")
    made = [remember(home, claude, f"Ticket:ATL-{i}", f"n{i}", now=T0 + i) for i in range(1, 8)]
    about = [f"Ticket:ATL-{i}" for i in range(1, 8)]
    with MemoryReader(home) as reader:
        whole = reader.notes_about(STORE, about, ["claude"])
        assert whole == list(reversed(made))
        monkeypatch.setattr(idlist, "MAX_IN_LIST", 2)
        monkeypatch.setattr("edgewise.memory.MAX_IN_LIST", 2)
        assert reader.notes_about(STORE, about, ["claude"]) == whole


# The guard ------------------------------------------------------------------------------------------------

# Every ``IN $name`` in src/edgewise, as (file, parameter): why it cannot reach Relate's cliff, or how
# it is chunked. A value starting "chunked" must be in a file that imports idlist or loops in pieces.
IN_PARAM = re.compile(r"(?<![\w$])IN (\$\w+)")
CHUNK_MARKERS = ("idlist", "_batches(", "READ_BATCH")
SAFE = {
    ("store.py", "$seqs"): "chunked: _batches pieces of 1,024",
    (
        "store.py",
        "$ids",
    ): "chunked: _batches pieces of 1,024 for subjects; the fence ids are the store's fences, a handful",
    ("region.py", "$ids"): "chunked: run_chunked in _present",
    ("region.py", "$out_types"): "schema relationship types, a handful",
    ("region.py", "$in_types"): "schema relationship types, a handful",
    ("region.py", "$labels"): "schema labels, a handful",
    (
        "region.py",
        "$excluded",
    ): "NOT IN inside a path pattern, so it cannot be split; the size of an exclude rule's reach",
    ("region.py", "$starts"): "a native walk's start nodes: at most NATIVE_MAX_STARTS (1) store ids",
    (
        "region.py",
        "$blocked",
    ): "NOT IN inside a path pattern, so it cannot be split; at most NATIVE_MAX_MEMBERS (65,536) store ids, "
    "past that the region walk runs the levels",
    (
        "region.py",
        "$roots",
    ): "a level walk's start nodes: _reach_statement runs the levels when they and the nodes to leave out "
    "pass NATIVE_MAX_MEMBERS (65,536) store ids, and the walk tests no seen list past that size",
    ("tiles.py", "$ids"): "a tile holds at most ITEMS_PER_TILE (256) items",
    ("tiles_build.py", "$ids"): "chunked: READ_BATCH pieces of 5,000",
    ("crew.py", "$crews"): "chunked: _in_pieces cuts the crew names with idlist.chunks",
    ("crew.py", "$regions"): "chunked: _in_pieces cuts the region ids with idlist.chunks",
    ("lifecycle/compile.py", "$ids"): "chunked: run_chunked in _rule_made",
    ("memory.py", "$ids"): "chunked: chunks() in notes_about",
    ("memory.py", "$authors"): "the agents of one reader's grants, a handful",
    ("ratchet.py", "$tokens"): "a grant's token chain, a handful",
    ("ledger.py", "$ids"): "chunked: run_chunked in homes",
    ("ledger.py", "$org_labels"): "the ORG_LABELS constant in ledger.py: five labels, fixed by code",
    ("ledger.py", "$org_types"): "the ORG_TYPES constant in ledger.py: six relationship types, fixed by code",
    ("ledger.py", "$chain_labels"): "the NODE_LABELS constant in ledger.py: six labels, fixed by code",
    (
        "ledger.py",
        "$chain_types",
    ): "the REL_TYPES constant in ledger.py: three relationship types, fixed by code",
    ("ledger.py", "$refs"): "a FOREACH loop over the references of one change, not a membership test",
    ("query.py", "$words"): "at most MAX_TERMS words and their variants",
    ("query.py", "$ids"): "templates only: every caller runs them through run_chunked or READ_BATCH pieces",
    ("query.py", "$out_types"): "schema relationship types, a handful",
    ("query.py", "$in_types"): "schema relationship types, a handful",
    ("query.py", "$types"): "the scope's relationship types (region_links), a handful",
    ("query.py", "$labels"): "schema labels, a handful",
    ("query.py", "$f"): "template only: shortest.expander runs it through run_chunked",
    (
        "query.py",
        "$own",
    ): "IN inside a path pattern, so it cannot be split; at most NATIVE_MAX_MEMBERS (65,536) store ids, "
    "past that the walker runs the levels",
    (
        "query.py",
        "$avoid",
    ): "NOT IN inside a path pattern, so it cannot be split; at most NATIVE_MAX_MEMBERS (65,536) node ids, "
    "past that region._shortest runs the levels",
    ("bench/arms.py", "$ids"): "baseline arm: search hits and one node's neighbours, tens of ids",
    ("relate_world/timing.py", "$ids"): "the few ids a timed walk chose",
    ("linear/build.py", "$keys"): "chunked: run_chunked in _fenced_items (team keys)",
}


def _sites() -> dict[tuple[str, str], list[int]]:
    found: dict[tuple[str, str], list[int]] = {}
    for path in sorted(SRC.rglob("*.py")):
        rel = path.relative_to(SRC).as_posix()
        if rel == "idlist.py":  # the helper only describes the statements
            continue
        for no, line in enumerate(path.read_text().splitlines(), 1):
            for param in IN_PARAM.findall(line):
                found.setdefault((rel, param), []).append(no)
    return found


def test_every_in_list_statement_is_chunked_or_judged_safe() -> None:
    sites = _sites()
    new = {k: v for k, v in sites.items() if k not in SAFE}
    assert not new, (
        "a new `IN $list` statement: Relate takes 60 s for one id past 65,536, so send the list "
        "through edgewise.idlist.run_chunked, or add it to SAFE here with the reason its list stays small: "
        f"{new}"
    )
    stale = sorted(set(SAFE) - set(sites))
    assert not stale, f"SAFE lists statements that are gone: {stale}"
    for (rel, _param), why in SAFE.items():
        if why.startswith("chunked"):
            assert any(m in (SRC / rel).read_text() for m in CHUNK_MARKERS), (
                f"{rel} says {why!r} but never chunks"
            )


def test_the_fetch_and_score_callers_are_the_chunked_ones() -> None:
    for rel in ("walker.py", "tiles_build.py"):
        text = (SRC / rel).read_text()
        assert "fetch_props(" in text
        assert "run_chunked(" in text or "READ_BATCH" in text
