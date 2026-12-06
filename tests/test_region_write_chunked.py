"""A region too big for one commit (``region._write_staged``): written into a hidden draft in commits,
checked, and swapped in by one small commit. These tests hold it to the README's promise that a region
write is all or nothing:

- a failure at every step of the write (every statement, commit and flush) and a real kill of the
  writing process leave the old region exactly as it was, or, once the swap has committed, the new one;
- a reader never sees half a region: another process cannot open the store while the write runs, and a
  read through the writer's own connection between its commits sees the old region whole;
- the chunked write ends in exactly the region the one transaction writes, for random regions, old
  regions and commit sizes (Hypothesis), on the test workspace and on world v2's crew scope;
- a region small enough for one commit is written as before, node for node and link for link.

"Exactly" is checked on the graph: Relate's file bytes differ between two copies given the same writes,
so ``dump`` reads every node (labels, properties) and every link (type, ends, properties) instead."""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Any

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as hs
from hypothesis.strategies import DataObject

from edgewise import RegionError, Store, StoreError, region
from edgewise.query import REGION_LABEL
from edgewise.region import (
    DRAFT_LABEL,
    SPARE_LABEL,
    WITHHOLDS,
    WRITE_BATCH,
    Region,
    _by_label,
    members_digest,
    sealed_rule,
)
from edgewise.scope import CompiledScope, Scope, compile_scope
from tests.conftest import ROOT, build_store, v2_schema
from tests.test_region import RULES, compiled

HIDDEN = frozenset({DRAFT_LABEL, SPARE_LABEL})
CREW = ROOT / "bench" / "v2" / "scope-crew.toml"
# The rule with the most members on the test workspace: ten nodes at depths 0 to 6.
WIDE = "the same rule without its exclude walks in"
ALL_AT_ONCE = 10**9  # a commit size no test region reaches: the one transaction
ENV = {**os.environ, "PYTHONPATH": os.pathsep.join([str(ROOT / "src"), str(ROOT)])}  # for child processes


# The graph a store holds ------------------------------------------------------------------------------


def _canon(value: Any) -> str:
    return json.dumps(value, sort_keys=True, default=str)


def _key(labels: Iterable[str], props: Mapping[str, Any]) -> str:
    ident = props.get("_id", props.get("id"))
    return _canon([sorted(labels), ident if ident is not None else props])


def dump(store: Store, *, hidden: bool = False) -> list[str]:
    """Every node and every link of the store, canonical and sorted. Without ``hidden``, what a reader
    can reach: the region's hidden copies and their links are left out (no reader matches them)."""
    out = []
    for r in store.run("MATCH (n) RETURN labels(n) AS l, n {.*} AS p"):
        if hidden or not HIDDEN & set(r["l"]):
            out.append(_canon({"node": sorted(r["l"]), "props": r["p"]}))
    for r in store.run(
        "MATCH (a)-[r]->(b) RETURN labels(a) AS al, a {.*} AS a, type(r) AS t, r {.*} AS p, "
        "labels(b) AS bl, b {.*} AS b"
    ):
        if hidden or not HIDDEN & set(r["al"]):
            out.append(
                _canon(
                    {"from": _key(r["al"], r["a"]), "type": r["t"], "to": _key(r["bl"], r["b"]), "p": r["p"]}
                )
            )
    return sorted(out)


def view(store: Store, scope: CompiledScope) -> tuple[Any, ...]:
    """What the region API reads for ``scope``: the node, members with depths, withheld items, every
    region, the fences, and what ``open_region`` opens (or the refusal it gives)."""
    rid = scope.region_id
    try:
        opened: Any = sorted(region.open_region(store, scope)[1])
    except RegionError as e:
        opened = str(e)
    return (
        region.load(store, rid),
        region.members(store, rid),
        region.withheld(store, rid),
        region.all_regions(store),
        region.fenced(store),
        opened,
    )


def hidden_copies(store: Store) -> dict[str, int]:
    rows = store.run(
        f"MATCH (g) WHERE g:{DRAFT_LABEL} OR g:{SPARE_LABEL} RETURN g.id AS id, count(g) AS n ORDER BY id"
    )
    return {str(r["id"]): int(r["n"]) for r in rows}


def node_ids(path: Path) -> list[str]:
    with Store.open(path) as st:
        return sorted(str(r["id"]) for r in st.run("MATCH (n) WHERE n._id IS NOT NULL RETURN n._id AS id"))


def copy(src: Path, dst: Path) -> Path:
    shutil.copy(src, dst)
    return dst


def write_as_of_8a172d0(
    store: Store,
    scope: CompiledScope,
    members: Mapping[str, int | None],
    *,
    sealed: bool = False,
    held: bool = False,
    withheld: Iterable[str] = (),
) -> Region:
    """``region.write`` exactly as it was at commit 8a172d0, before chunked writes: the reference a
    small region must still match statement for statement."""
    start = scope.start
    if start is not None:
        start = tuple(s for s in start if s in members)
    rg = Region(
        id=scope.region_id,
        scope=scope.id,
        rule=sealed_rule(scope.rule, held=held, kept=frozenset(members)) if sealed else scope.rule,
        rule_digest=scope.rule_digest,
        start=start,
        depth=scope.depth,
        members=len(members),
        members_digest=members_digest(members),
    )
    store.run(
        f"CREATE CONSTRAINT {REGION_LABEL}_id IF NOT EXISTS FOR (g:{REGION_LABEL}) REQUIRE g.id IS UNIQUE"
    )
    with store.transaction():
        store.run(f"MATCH (g:{REGION_LABEL} {{id: $id}}) DETACH DELETE g", {"id": rg.id})
        props = {
            "id": rg.id,
            "scope": rg.scope,
            "rule": rg.rule,
            "rule_digest": rg.rule_digest,
            "start": list(rg.start) if rg.start is not None else None,
            "depth": rg.depth,
            "members": rg.members,
            "members_digest": rg.members_digest,
        }
        store.run(f"CREATE (g:{REGION_LABEL}) SET g = $props", {"props": props})
        for label, ids in _by_label(store, members).items():
            for i in range(0, len(ids), WRITE_BATCH):
                rows = [{"id": n, "depth": members[n]} for n in ids[i : i + WRITE_BATCH]]
                made = store.run(
                    f"MATCH (g:{REGION_LABEL} {{id: $rid}}) UNWIND $rows AS row "
                    f"MATCH (n:{label} {{_id: row.id}}) CREATE (g)-[s:SEES]->(n) SET s.depth = row.depth "
                    "RETURN count(*) AS made",
                    {"rid": rg.id, "rows": rows},
                )
                if int(made[0]["made"]) != len(rows):
                    raise RegionError(f"A {label} member left the store while its region was written.")
        for label, ids in _by_label(store, rg.start or ()).items():
            store.run(
                f"MATCH (g:{REGION_LABEL} {{id: $rid}}) UNWIND $ids AS sid "
                f"MATCH (n:{label} {{_id: sid}}) CREATE (g)-[:STARTS_AT]->(n)",
                {"rid": rg.id, "ids": ids},
            )
        held_out = sorted(set(withheld) - set(members))
        for label, ids in _by_label(store, held_out).items():
            for i in range(0, len(ids), WRITE_BATCH):
                store.run(
                    f"MATCH (g:{REGION_LABEL} {{id: $rid}}) UNWIND $ids AS wid "
                    f"MATCH (n:{label} {{_id: wid}}) CREATE (g)-[:{WITHHOLDS}]->(n)",
                    {"rid": rg.id, "ids": ids[i : i + WRITE_BATCH]},
                )
    return rg


# A connection that fails, or kills its process, at one chosen step -------------------------------------


class PowerCut(Exception):
    """The failure injected at one step of a write."""


class Faulty:
    """The store's connection, counting every ``execute``, ``commit`` and ``flush`` as a step. At step
    ``at`` (or the first step ``when`` holds for) it raises ``PowerCut`` (or, with ``kill``, SIGKILLs its
    own process) before the step runs.
    ``after_flush`` runs after every flush, when the connection has committed everything it wrote."""

    def __init__(
        self,
        conn: Any,
        at: int | None = None,
        *,
        when: Callable[[list[str]], bool] | None = None,
        kill: bool = False,
        after_flush: Callable[[], None] | None = None,
    ) -> None:
        self.__dict__.update(conn=conn, at=at, when=when, kill=kill, after_flush=after_flush, steps=[])

    def __getattr__(self, name: str) -> Any:
        return getattr(self.conn, name)

    def __setattr__(self, name: str, value: Any) -> None:
        setattr(self.conn, name, value)

    def _step(self, what: str) -> None:
        self.steps.append(what)
        if (self.at is not None and len(self.steps) - 1 == self.at) or (self.when and self.when(self.steps)):
            if self.kill:
                os.kill(os.getpid(), signal.SIGKILL)
            raise PowerCut(f"step {self.at}: {what}")

    def execute(self, query: str, params: Any = None) -> Any:
        self._step("execute " + " ".join(query.split())[:120])
        return self.conn.execute(query, params)

    def commit(self) -> None:
        self._step("commit")
        self.conn.commit()

    def flush(self) -> None:
        self._step("flush")
        self.conn.flush()
        if self.after_flush is not None:
            self.after_flush()


def plug(st: Store, conn: Any) -> None:
    """Put ``conn`` in as the store's connection: a ``Faulty`` one, or the real one back."""
    st._conn = conn


def swap_commit(steps: list[str]) -> int:
    """The step that commits the swap: the first commit after the draft is relabelled the region."""
    relabel = next(i for i, s in enumerate(steps) if f"REMOVE g:{DRAFT_LABEL} SET g:{REGION_LABEL}" in s)
    return next(i for i in range(relabel, len(steps)) if steps[i] == "commit")


# Fixtures ---------------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def base(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_store(tmp_path_factory.mktemp("chunked") / "base.rl")


@pytest.fixture(scope="module")
def wide() -> CompiledScope:
    return compiled(RULES[WIDE][0])


def old_members() -> dict[str, int | None]:
    """An old region for ``WIDE`` that differs from the new one every way a patch can: a member to drop
    (the Doc), depths to change, members to add (the Beacon side and the start, so its STARTS_AT link
    too), and one depth that is none."""
    return {"Ticket:ATL-1": 2, "Ticket:ATL-2": 1, "Person:ana": None, "Doc:docs/export.md": 3}


NEW_WITHHELD = ("Doc:docs/export.md", "Ticket:ATL-404")  # one held out of the store's items, one not in it


def setup_store(base: Path, dst: Path, scope: CompiledScope, state: str) -> Path:
    """A store whose region for ``scope`` is the old one, with no hidden copy (``live``), with a spare
    left by an earlier chunked write (``spare``), or with a draft left by a write that failed part way
    (``draft``)."""
    path = copy(base, dst)
    with Store.open(path, read_only=False) as st:
        if state == "live":
            region.write(st, scope, old_members(), withheld=["Person:lint-bot"], commit_links=ALL_AT_ONCE)
        else:
            region.write(st, scope, {"Project:ATL": 0}, commit_links=1)
            region.write(st, scope, old_members(), withheld=["Person:lint-bot"], commit_links=1)
        if state == "draft":
            real = st._conn
            # Cut before the third commit: the draft was made (first) and patched once (second).
            plug(st, Faulty(real, when=lambda steps: steps[-1] == "commit" and steps.count("commit") == 3))
            with pytest.raises(PowerCut):
                region.write(st, scope, {"Ticket:BCN-4": 5, "Person:ana": 1}, commit_links=1)
            plug(st, real)
        assert hidden_copies(st) == ({} if state == "live" else {scope.region_id: 1})
        if state == "draft":
            assert st.run(f"MATCH (g:{DRAFT_LABEL}) RETURN count(g) AS n")[0]["n"] == 1
    return path


def reference(base: Path, dst: Path, scope: CompiledScope) -> tuple[list[str], tuple[Any, ...]]:
    """The store, and the region view, after the old region and then the new one, each in one
    transaction as of 8a172d0."""
    path = copy(base, dst)
    with Store.open(path, read_only=False) as st:
        write_as_of_8a172d0(st, scope, old_members(), withheld=["Person:lint-bot"])
        write_as_of_8a172d0(st, scope, region.compute(st, scope), withheld=NEW_WITHHELD)
        return dump(st), view(st, scope)


# Small regions: written as before ----------------------------------------------------------------------


@pytest.mark.parametrize("name", sorted(RULES))
def test_a_small_region_is_written_as_before_node_for_node(
    base: Path, tmp_path: Path, name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    def never(*_: Any) -> None:
        raise AssertionError("a region that fits one commit was written in pieces")

    monkeypatch.setattr(region, "_write_staged", never)
    scope = compiled(RULES[name][0])
    before, now = copy(base, tmp_path / "before.rl"), copy(base, tmp_path / "now.rl")
    with Store.open(before, read_only=False) as old, Store.open(now, read_only=False) as new:
        members = region.compute(new, scope)
        assert members == RULES[name][1]
        some = dict(list(members.items())[:1])
        others = [*[n for n in node_ids(base) if n not in members][:3], "Ticket:ATL-404"]
        steps: list[tuple[Mapping[str, int | None], dict[str, Any]]] = [
            (some, {}),
            (members, {"withheld": others}),
            (members, {"sealed": True}),
            (members, {"sealed": True, "held": True, "withheld": others[:1]}),
            ({}, {}),
            (members, {}),
        ]
        for m, kw in steps:
            assert region.write(new, scope, m, **kw) == write_as_of_8a172d0(old, scope, m, **kw)
            assert dump(new, hidden=True) == dump(old, hidden=True)
            assert view(new, scope) == view(old, scope)
        assert region.remove(new, scope.region_id)
        assert region.remove(old, scope.region_id)
        assert dump(new, hidden=True) == dump(old, hidden=True)


# The chunked write ends where the one transaction ends ------------------------------------------------


def test_the_chunked_write_stores_what_the_one_transaction_stores(
    base: Path, tmp_path: Path, wide: CompiledScope
) -> None:
    want_dump, want_view = reference(base, tmp_path / "ref.rl", wide)
    for state in ("live", "spare", "draft"):
        for commit_links in (1, 2, 3, 7):
            path = setup_store(base, tmp_path / f"{state}-{commit_links}.rl", wide, state)
            with Store.open(path, read_only=False) as st:
                members = region.compute(st, wide)
                region.write(st, wide, members, withheld=NEW_WITHHELD, commit_links=commit_links)
                assert view(st, wide) == want_view
                assert dump(st) == want_dump
                assert hidden_copies(st) == {wide.region_id: 1}
                assert st.run(f"MATCH (g:{DRAFT_LABEL}) RETURN count(g) AS n")[0]["n"] == 0
            path.unlink()


DEPTH = hs.one_of(hs.none(), hs.integers(0, 6))


@hs.composite
def regions(draw: hs.DrawFn, ids: list[str]) -> dict[str, Any]:
    members = draw(hs.dictionaries(hs.sampled_from(ids), DEPTH, max_size=len(ids)))
    withheld = draw(hs.lists(hs.sampled_from([*ids, "Ticket:ATL-404", "Person:nobody"]), max_size=6))
    return {"members": members, "withheld": withheld, "sealed": draw(hs.booleans())}


@pytest.fixture(scope="module")
def ids(base: Path) -> list[str]:
    return node_ids(base)


@settings(
    max_examples=60,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)
@given(data=hs.data())
def test_any_chunked_write_ends_in_the_region_the_one_transaction_writes(
    base: Path, ids: list[str], data: DataObject
) -> None:
    name = data.draw(hs.sampled_from(sorted(RULES)), label="rule")
    scope = compiled(RULES[name][0])
    writes = data.draw(hs.lists(regions(ids), min_size=1, max_size=4), label="writes")
    sizes = data.draw(
        hs.lists(hs.integers(1, 12), min_size=len(writes), max_size=len(writes)), label="commit_links"
    )
    with tempfile.TemporaryDirectory() as tmp:
        one, pieces = copy(base, Path(tmp) / "one.rl"), copy(base, Path(tmp) / "pieces.rl")
        with Store.open(one, read_only=False) as a, Store.open(pieces, read_only=False) as b:
            for w, size in zip(writes, sizes, strict=True):
                m, kw = w["members"], {"withheld": w["withheld"], "sealed": w["sealed"]}
                assert region.write(b, scope, m, commit_links=size, **kw) == write_as_of_8a172d0(
                    a, scope, m, **kw
                )
                assert view(b, scope) == view(a, scope)
                assert dump(b) == dump(a)
                assert all(n == 1 for n in hidden_copies(b).values())
                assert not b.run(f"MATCH (g:{DRAFT_LABEL}) RETURN g.id AS id")


@pytest.mark.parametrize("commit_links", [500, 3000])  # the crew region has 3,708 members
def test_world_v2_crew_region_in_pieces_is_the_one_transaction_region(
    v2_store_path: Path, tmp_path: Path, commit_links: int
) -> None:
    one, pieces = copy(v2_store_path, tmp_path / "one.rl"), copy(v2_store_path, tmp_path / "pieces.rl")
    with Store.open(one, read_only=False) as a, Store.open(pieces, read_only=False) as b:
        scope = compile_scope(Scope.load(CREW), v2_schema())
        members = region.compute(a, scope)
        assert len(members) > commit_links
        fewer = dict(sorted(members.items())[: len(members) // 2])
        for m in (members, fewer, members):
            write_as_of_8a172d0(a, scope, m)
            region.write(b, scope, m, commit_links=commit_links)
            assert view(b, scope) == view(a, scope)
            rows = (
                f"MATCH (g:{REGION_LABEL})-[r]->(n) RETURN g.id AS g, type(r) AS t, r.depth AS d, n._id AS n"
            )
            assert sorted(map(_canon, b.run(rows))) == sorted(map(_canon, a.run(rows)))
        assert hidden_copies(b) == {scope.region_id: 1}


# A failure at every step leaves the old region whole -------------------------------------------------


@pytest.mark.parametrize("state", ["live", "spare", "draft"])
def test_a_failure_at_any_step_leaves_the_old_region_or_the_new_one_whole(
    base: Path, tmp_path: Path, wide: CompiledScope, state: str
) -> None:
    after_dump, after_view = reference(base, tmp_path / "ref.rl", wide)
    start = setup_store(base, tmp_path / "start.rl", wide, state)
    with Store.open(start) as st:
        before_dump, before_view = dump(st), view(st, wide)
    assert before_view != after_view

    # A dry run: every step of the write, and what a reader sees after each commit is flushed.
    dry = copy(start, tmp_path / "dry.rl")
    seen: list[bool] = []
    with Store.open(dry, read_only=False) as st:
        real = st._conn

        def read_between_commits() -> None:
            plug(st, real)  # read as any reader would, outside the step count
            try:
                now = (dump(st), view(st, wide))
                assert now in ((before_dump, before_view), (after_dump, after_view)), "half a region"
                seen.append(now == (after_dump, after_view))
                with pytest.raises(StoreError, match=r"locked|cannot open"):
                    Store.open(dry)
                if len(seen) == 1:  # and from another process, once
                    code = f"from edgewise import Store; Store.open({str(dry)!r})"
                    other = subprocess.run(
                        [sys.executable, "-c", code], env=ENV, capture_output=True, text=True
                    )
                    assert other.returncode != 0
                    assert "StoreError" in other.stderr
            finally:
                plug(st, faulty)

        faulty = Faulty(real, after_flush=read_between_commits)
        plug(st, faulty)
        region.write(st, wide, region.compute(st, wide), withheld=NEW_WITHHELD, commit_links=2)
        plug(st, real)
        steps = list(faulty.steps)
    swap = swap_commit(steps)
    assert seen[-1], "the swap shows the new region"
    assert not any(seen[:-1]), "only the swap shows the new region"
    assert sum(1 for s in steps if s == "commit") >= 5

    for at in range(len(steps)):
        path = copy(start, tmp_path / "cut.rl")
        with Store.open(path, read_only=False) as st:
            real = st._conn
            plug(st, Faulty(real, at=at))
            with pytest.raises(PowerCut):
                region.write(st, wide, region.compute(st, wide), withheld=NEW_WITHHELD, commit_links=2)
            plug(st, real)
            want = (before_dump, before_view) if at <= swap else (after_dump, after_view)
            assert (dump(st), view(st, wide)) == want, f"cut at {steps[at]!r} (step {at} of {len(steps)})"
            assert all(n == 1 for n in hidden_copies(st).values())
            # The next write ends exact, from whatever the cut left.
            region.write(st, wide, region.compute(st, wide), withheld=NEW_WITHHELD, commit_links=2)
            assert (dump(st), view(st, wide)) == (after_dump, after_view)
            assert hidden_copies(st) == {wide.region_id: 1}
        path.unlink()


def test_a_member_missing_from_the_store_fails_like_the_one_transaction(
    base: Path, tmp_path: Path, wide: CompiledScope
) -> None:
    path = setup_store(base, tmp_path / "s.rl", wide, "spare")
    with Store.open(path, read_only=False) as st:
        before = dump(st), view(st, wide)
        gone = {**region.compute(st, wide), "Ticket:ATL-404": 2}
        for size in (1, ALL_AT_ONCE):
            with pytest.raises(
                RegionError, match="A Ticket member left the store while its region was written"
            ):
                region.write(st, wide, gone, commit_links=size)
            assert (dump(st), view(st, wide)) == before


def test_remove_takes_the_hidden_copies_with_the_region(
    base: Path, tmp_path: Path, wide: CompiledScope
) -> None:
    clean = copy(base, tmp_path / "clean.rl")
    for state in ("spare", "draft"):
        path = setup_store(base, tmp_path / f"{state}.rl", wide, state)
        with Store.open(path, read_only=False) as st, Store.open(clean) as want:
            assert region.remove(st, wide.region_id)
            assert hidden_copies(st) == {}
            assert dump(st, hidden=True) == dump(want, hidden=True)


# A real kill -------------------------------------------------------------------------------------------


def child_main(spec_path: str) -> None:
    """Run in a child process: the write of ``WIDE``'s region, killed by SIGKILL at step ``at``."""
    spec = json.loads(Path(spec_path).read_text())
    scope = compiled(RULES[WIDE][0])
    with Store.open(Path(spec["path"]), read_only=False) as st:
        plug(st, Faulty(st._conn, at=spec["at"], kill=True))
        region.write(st, scope, region.compute(st, scope), withheld=NEW_WITHHELD, commit_links=2)
    raise SystemExit("the kill did not happen")


def test_a_process_killed_at_any_commit_leaves_the_old_region_or_the_new_one_whole(
    base: Path, tmp_path: Path, wide: CompiledScope
) -> None:
    after_dump, after_view = reference(base, tmp_path / "ref.rl", wide)
    start = setup_store(base, tmp_path / "start.rl", wide, "spare")
    with Store.open(start) as st:
        before = dump(st), view(st, wide)
    dry = copy(start, tmp_path / "dry.rl")
    with Store.open(dry, read_only=False) as st:
        faulty = Faulty(st._conn)
        plug(st, faulty)
        region.write(st, wide, region.compute(st, wide), withheld=NEW_WITHHELD, commit_links=2)
        plug(st, faulty.conn)
    steps = list(faulty.steps)
    swap = swap_commit(steps)
    commits = [i for i, s in enumerate(steps) if s == "commit"]
    # Killed before the first, a middle and the last commit of the draft, before the swap commits, and
    # right after it (before its flush).
    kills = sorted({commits[0], commits[len(commits) // 2], commits[-2], swap, swap + 1})
    for at in kills:
        path = copy(start, tmp_path / "killed.rl")
        spec = tmp_path / "spec.json"
        spec.write_text(json.dumps({"path": str(path), "at": at}))
        code = f"from tests.test_region_write_chunked import child_main; child_main({str(spec)!r})"
        proc = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=ENV, capture_output=True, text=True)
        assert proc.returncode == -signal.SIGKILL, proc.stderr[-2000:]
        with Store.open(path, read_only=False) as st:
            want = before if at <= swap else (after_dump, after_view)
            assert (dump(st), view(st, wide)) == want, f"killed at {steps[at]!r}"
            region.write(st, wide, region.compute(st, wide), withheld=NEW_WITHHELD, commit_links=2)
            assert (dump(st), view(st, wide)) == (after_dump, after_view)
        path.unlink()
