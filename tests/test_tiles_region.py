"""Regions at scale (``tiles_region``): the chunked search, the search over a stream of links and the
chunked write give exactly what ``region.compute`` and ``region.write`` give, on every rule of the test
workspace and on world v2's crew scope."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import relate

from edgewise import RegionError, Store, region, tiles_region
from edgewise.query import REGION_LABEL
from edgewise.scope import CompiledScope, Scope, compile_scope
from tests.conftest import ROOT, build_store, v2_schema
from tests.test_region import FENCED, RULES, TWO_TICKETS, compiled

CREW = ROOT / "bench" / "v2" / "scope-crew.toml"


def links_of(store: Store) -> tuple[dict[str, str], list[tuple[str, str, str]]]:
    """Every stored node's id and label, and every link between two of them, as a world on files has."""
    label_of: dict[str, str] = {}
    for row in store.run("MATCH (n) WHERE n._id IS NOT NULL RETURN n._id AS id, labels(n) AS l"):
        label_of[str(row["id"])] = str(row["l"][0])
    links = [
        (str(r["a"]), str(r["t"]), str(r["b"]))
        for r in store.run(
            "MATCH (a)-[r]->(b) WHERE a._id IS NOT NULL AND b._id IS NOT NULL "
            "RETURN a._id AS a, type(r) AS t, b._id AS b"
        )
    ]
    return label_of, links


@pytest.fixture(scope="module")
def shared(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_store(tmp_path_factory.mktemp("tiles-region") / "work.rl")


@pytest.fixture
def reader(shared: Path) -> Iterator[Store]:
    with Store.open(shared) as st:
        yield st


@pytest.fixture(scope="module")
def v2_crew(v2_store_path: Path) -> CompiledScope:
    return compile_scope(Scope.load(CREW), v2_schema())


# The same members ---------------------------------------------------------------------------------------


@pytest.mark.parametrize("name", sorted(RULES))
@pytest.mark.parametrize("chunk", [1, 2, tiles_region.CHUNK])
def test_the_chunked_search_reaches_what_region_compute_reaches(reader: Store, name: str, chunk: int) -> None:
    scope = compiled(RULES[name][0])
    want = region.compute(reader, scope)
    assert want == RULES[name][1]
    assert tiles_region.compute(reader, scope, chunk=chunk) == want


@pytest.mark.parametrize("name", sorted(RULES))
def test_the_search_over_links_reaches_what_region_compute_reaches(reader: Store, name: str) -> None:
    scope = compiled(RULES[name][0])
    label_of, links = links_of(reader)
    assert tiles_region.compute_links(scope, label_of, links) == region.compute(reader, scope)


def test_the_exclude_is_the_same(reader: Store) -> None:
    scope = compiled(FENCED)
    assert tiles_region.excluded(reader, scope, chunk=1) == region.excluded(reader, scope)
    label_of, links = links_of(reader)
    graph = tiles_region.LinkGraph(sorted(label_of), links)
    assert tiles_region.excluded_links(scope, graph) == region.excluded(reader, scope)
    assert tiles_region.excluded_links(compiled(TWO_TICKETS), graph) == frozenset()
    assert tiles_region.excluded(reader, compiled(TWO_TICKETS)) == frozenset()


@pytest.mark.parametrize("chunk", [7, tiles_region.CHUNK])
def test_world_v2_crew_region_is_the_same_every_way(
    v2_store_path: Path, v2_crew: CompiledScope, chunk: int
) -> None:
    with Store.open(v2_store_path) as st:
        want = region.compute(st, v2_crew)
        assert len(want) > 1000
        assert tiles_region.compute(st, v2_crew, chunk=chunk) == want
        label_of, links = links_of(st)
    graph = tiles_region.LinkGraph(sorted(label_of), links)
    assert graph.dropped == 0
    assert tiles_region.compute_links(v2_crew, label_of, graph) == want


# The same refusals --------------------------------------------------------------------------------------


def test_a_missing_start_is_refused_both_ways(reader: Store) -> None:
    scope = compiled(TWO_TICKETS.replace("ATL-2", "ATL-99"))
    with pytest.raises(RegionError, match="The start node Ticket:ATL-99 is not in this store"):
        tiles_region.compute(reader, scope)
    label_of, links = links_of(reader)
    with pytest.raises(RegionError, match="The start node Ticket:ATL-99 is not in the store"):
        tiles_region.compute_links(scope, label_of, links)


def test_a_start_inside_the_exclude_is_refused_both_ways(reader: Store) -> None:
    scope = compiled(FENCED.replace('start = ["Project:ATL"]', 'start = ["Ticket:BCN-4"]'))
    with pytest.raises(RegionError, match="inside what the rule excludes"):
        region.compute(reader, scope)
    with pytest.raises(RegionError, match="inside what the rule excludes"):
        tiles_region.compute(reader, scope)
    label_of, links = links_of(reader)
    with pytest.raises(RegionError, match="inside what the rule excludes"):
        tiles_region.compute_links(scope, label_of, links)


def test_links_to_unknown_nodes_are_counted_not_followed(reader: Store) -> None:
    label_of, links = links_of(reader)
    graph = tiles_region.LinkGraph(sorted(label_of), [*links, ("Ticket:ATL-2", "BLOCKS", "Ticket:GONE")])
    assert graph.dropped == 1
    scope = compiled(TWO_TICKETS)
    assert tiles_region.compute_links(scope, label_of, graph) == region.compute(reader, scope)


# A level too big for one value ----------------------------------------------------------------------------


class Strict:
    """A store whose statements fail, as Relate does past its 256 MB value limit, when they carry more
    than ``most`` frontier nodes."""

    def __init__(self, store: Store, most: int) -> None:
        self.store, self.most, self.calls, self.refused = store, most, 0, 0
        self.schema = store.schema

    def run(self, cypher: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        frontier = sum(len(v) for k, v in (params or {}).items() if k.startswith("f") and isinstance(v, list))
        self.calls += 1
        if frontier > self.most:
            self.refused += 1
            raise relate.DataError("the expression built a single value of 256 MB, over the limit")
        return self.store.run(cypher, params)

    def fenced_ids(self) -> frozenset[str]:
        return self.store.fenced_ids()

    def fence_rows(self) -> list[dict[str, Any]]:
        return self.store.fence_rows()


def test_a_level_too_big_for_one_value_is_halved_until_it_fits(reader: Store) -> None:
    scope = compiled(RULES["the same rule without its exclude walks in"][0])
    strict = Strict(reader, most=1)
    got = tiles_region.compute(strict, scope, chunk=64)  # type: ignore[arg-type]
    assert got == region.compute(reader, scope)
    assert strict.refused > 0


def test_one_node_too_big_alone_is_refused_plainly(reader: Store) -> None:
    strict = Strict(reader, most=0)
    with pytest.raises(RegionError, match=r"alone pass Relate's 256 MB value limit.*compute_links"):
        tiles_region.compute(strict, compiled(TWO_TICKETS))  # type: ignore[arg-type]


def test_other_errors_are_not_retried(reader: Store) -> None:
    class Broken(Strict):
        def run(self, cypher: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
            if any(k.startswith("f") for k in params or {}):
                raise relate.DataError("a type mismatch")
            return self.store.run(cypher, params)

    with pytest.raises(relate.DataError, match="type mismatch"):
        tiles_region.compute(Broken(reader, most=10**9), compiled(TWO_TICKETS))  # type: ignore[arg-type]


# Writing in chunks ------------------------------------------------------------------------------------------


def stored(store: Store, region_id: str) -> tuple[dict[str, Any], dict[str, int | None], list[str]]:
    node = store.run(f"MATCH (g:{REGION_LABEL} {{id: $id}}) RETURN g {{.*}} AS g", {"id": region_id})
    starts = store.run(
        f"MATCH (:{REGION_LABEL} {{id: $id}})-[:STARTS_AT]->(n) RETURN n._id AS id ORDER BY id",
        {"id": region_id},
    )
    assert len(node) == 1
    return dict(node[0]["g"]), region.members(store, region_id), [str(r["id"]) for r in starts]


@pytest.mark.parametrize("name", ["several starts", "an exclude is never entered, nor walked through"])
def test_the_chunked_write_stores_what_region_write_stores(tmp_path: Path, name: str) -> None:
    scope = compiled(RULES[name][0])
    one, many = build_store(tmp_path / "one.rl"), build_store(tmp_path / "many.rl")
    with Store.open(one, read_only=False) as st:
        a = region.write(st, scope, region.compute(st, scope))
        want = stored(st, scope.region_id)
    with Store.open(many, read_only=False) as st:
        b = tiles_region.write(st, scope, tiles_region.compute(st, scope), commit_links=1)
        got = stored(st, scope.region_id)
        assert region.open_region(st, scope)[1] == frozenset(want[1])
    assert a == b
    assert got == want


def test_writing_again_replaces_the_region(tmp_path: Path) -> None:
    scope = compiled(RULES["two steps"][0])
    path = build_store(tmp_path / "w.rl")
    with Store.open(path, read_only=False) as st:
        tiles_region.write(st, scope, {"Ticket:ATL-2": 0}, commit_links=1)
        tiles_region.write(st, scope, region.compute(st, scope), commit_links=2)
        _, members, starts = stored(st, scope.region_id)
        assert members == RULES["two steps"][1]
        assert starts == ["Ticket:ATL-2"]


def test_a_half_written_region_is_refused(tmp_path: Path) -> None:
    scope = compiled(TWO_TICKETS)
    path = build_store(tmp_path / "half.rl")
    with Store.open(path, read_only=False) as st:
        real = st.run

        def crash(cypher: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
            if "SET g.members = $n" in cypher:
                raise RuntimeError("power cut")
            return real(cypher, params)

        st.run = crash  # type: ignore[method-assign]
        with pytest.raises(RuntimeError, match="power cut"):
            tiles_region.write(st, scope, region.compute(st, scope), commit_links=1)
        st.run = real  # type: ignore[method-assign]
        with pytest.raises(RegionError, match="does not match its digest"):
            region.open_region(st, scope)


def test_a_read_only_store_is_refused(reader: Store) -> None:
    scope = compiled(TWO_TICKETS)
    with pytest.raises(RegionError, match="Open the store for writing"):
        tiles_region.write(reader, scope, {"Ticket:ATL-2": 0})
