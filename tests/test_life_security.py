"""Security of the lifecycle: the guarantees G9 to G13 and the attack table of the lifecycle spec (sections
13.1 and 13.3), each as a test or a property.

What runs where. G9, G10 and G11 as properties on random worlds, the same three on world v2, the leak
sweep with its lifecycle canaries (and the controls that prove the sweep can fail) and the G13 oracle's own
checks run on today's code. Without the lifecycle package they prove the floor the lifecycle must keep:
facts and fences planted in a store, other agents' work and other regions change nothing an agent sees.

The rest needs the lifecycle package (``edgewise.lifecycle``). Each such test skips, saying what it waits
for, until that code is merged, and then runs as written: a resolver that is still the interface alone
(``NotImplementedError``) counts as not merged; the walker counts as reading the lifecycle once
``Edgewise.open`` takes ``as_of`` (spec section 6).

Cases per property: ``EDGEWISE_LIFE_EXAMPLES`` (G9 and G10 at that number, G11 at half of it).
"""

from __future__ import annotations

import importlib
import inspect
import itertools
import json
import os
import random
import re
import shutil
import tempfile
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from types import ModuleType
from typing import Any
from unittest import mock

import pytest
from hypothesis import HealthCheck, event, given, settings
from hypothesis import strategies as st

from edgewise import Edgewise, EdgewiseError, Home, Store, grant_for_store, region
from edgewise.region import RegionError
from edgewise.relate_world import leaks
from edgewise.relate_world.leaks import LifeCanary, LifeFact
from edgewise.render import render
from edgewise.scope import CompiledScope, Direction, Scope, compile_scope
from tests.conftest import EDGES, NODES, build_store, test_schema
from tests.test_fences_as_walls import fenced_oracle
from tests.test_life_regression import F
from tests.test_property import VOCAB, graphs, scope_texts
from tests.test_region_rank import WAYS, _fusing, _hide_changes, _small_world, _transcript, calls

EXAMPLES = int(os.environ.get("EDGEWISE_LIFE_EXAMPLES", "60"))
AS_OF = "2026-12-03T00:00:00Z"
SCHEMA = test_schema()

Node = tuple[str, dict[str, Any]]
Edge = tuple[str, str, str]
Op = tuple[Any, ...]

PROPERTY = settings(
    max_examples=EXAMPLES,
    deadline=None,
    suppress_health_check=[
        HealthCheck.too_slow,
        HealthCheck.data_too_large,
        HealthCheck.function_scoped_fixture,
    ],
)


# What the lifecycle code offers today ------------------------------------------------------------------


def _life() -> ModuleType:
    return pytest.importorskip("edgewise.lifecycle", reason="needs the lifecycle package (lane A)")


def _resolver() -> ModuleType:
    """The lifecycle package with a working resolver, or a skip."""
    life = _life()
    try:
        life.compute("r", frozenset(), [], life.as_of_instant(AS_OF))
    except NotImplementedError:
        pytest.skip("the lifecycle resolver is the interface only (compute is not written yet)")
    return life


def _walker_reads_life() -> None:
    if "as_of" not in inspect.signature(Edgewise.open).parameters:
        pytest.skip("the walker does not read the lifecycle yet (Edgewise.open takes no as_of)")


def _region_reads_fences() -> bool:
    """Whether region compute reads ``EwFence`` (spec 3.6): until it does, a fence changes nothing."""
    return leaks.FENCE_LABEL in inspect.getsource(region)


def _counted(start: int = 1) -> Callable[[], Any]:
    """Session and answer ids from a counter, so two runs compare byte for byte. Each caller gets its own
    counter: agent B's ids never depend on how many ids agent A drew."""
    count = itertools.count(start)

    @contextmanager
    def ids() -> Iterator[None]:
        with mock.patch("secrets.token_hex", lambda nbytes=32: f"{next(count):0{2 * nbytes}x}"):
            yield

    return ids


def _members(path: Path, scope: CompiledScope) -> dict[str, int | None]:
    with Store.open(path, read_only=True) as store:
        return region.compute(store, scope)


def _plant(path: Path, name: str, facts: Sequence[LifeFact] = (), fenced: Sequence[str] = ()) -> None:
    """Note facts and fences, as the importer and ``rules apply`` write them (``leaks.plant_life``)."""
    leaks.plant_life(path, [LifeCanary(name, tuple(facts), (), (), (), (), fenced=tuple(fenced))])


def _missing(node_id: str, n: int) -> str:
    """An id of the same label that no store holds."""
    return f"{node_id.split(':', 1)[0]}:life-missing-{n}"


# Random lifecycle facts: every field, about any id (members, hidden items, ids no store holds).


def _fact(ids: Sequence[str]) -> st.SearchStrategy[LifeFact]:
    some_id = st.sampled_from([*ids, "Ticket:life-missing-1", "Doc:life-missing-2"])
    text = st.lists(st.sampled_from(VOCAB), min_size=1, max_size=3).map(" ".join)
    return st.one_of(
        st.builds(
            LifeFact, some_id, st.just("status"), st.just("set"), st.sampled_from(["outdated", "live"])
        ),
        st.builds(LifeFact, some_id, st.just("replaced_by"), st.just("set"), some_id),
        st.builds(LifeFact, some_id, st.just("same_as"), st.just("set"), some_id),
        st.builds(LifeFact, some_id, st.just("conflict"), st.just("add"), some_id),
        st.builds(LifeFact, some_id, st.just("alias"), st.just("add"), text),
        st.builds(LifeFact, some_id, st.just("tag"), st.just("add"), st.sampled_from(VOCAB)),
        st.builds(LifeFact, some_id, st.just("pin"), st.just("set"), text),
        st.builds(LifeFact, some_id, st.just("tier"), st.just("set"), st.sampled_from(["truth", "draft"])),
        st.builds(LifeFact, some_id, st.just("expires"), st.just("set"), st.just("2026-06-01")),
        st.builds(LifeFact, some_id, st.just("lens"), st.just("add"), st.sampled_from(["ops", "eng"])),
    )


# G9: the lifecycle never changes a region's members; a fence is a wall -----------------------------------


@PROPERTY
@given(world=graphs().flatmap(lambda g: st.tuples(st.just(g), scope_texts(g[0]))), data=st.data())
def test_g9_facts_never_change_members_and_fences_are_walls(
    world: tuple[tuple[dict[str, Node], set[Edge]], str], data: st.DataObject
) -> None:
    (nodes, edges), scope_text = world
    with tempfile.TemporaryDirectory() as tmp:
        path = _small_world(Path(tmp) / "g.rl", nodes, edges)
        scope = compile_scope(Scope.from_toml(scope_text), SCHEMA)
        try:
            before = _members(path, scope)
        except RegionError:
            event("region refused: a start node is excluded")
            return
        ids = sorted(nodes)
        facts = data.draw(st.lists(_fact(ids), max_size=40), label="facts")
        _plant(path, "g9-facts", facts)
        assert _members(path, scope) == before, "a lifecycle fact moved the region"
        fenced = (
            data.draw(st.lists(st.sampled_from(ids), unique=True, max_size=4), label="fenced") if ids else []
        )
        _plant(path, "g9-fence", fenced=fenced)
        after = _members(path, scope)
        assert set(after) <= set(before), "a fence added a member"
        assert all((after[i] or 0) >= (before[i] or 0) for i in after), "a fence shortened a depth"
        if _region_reads_fences():
            assert not set(after) & set(fenced), "a fenced item is still a member"
        with Store.open(path, read_only=True) as store:
            avoid = region.excluded(store, scope)
        want, oracle = fenced_oracle(Path(tmp), nodes, edges, scope, fenced, avoid)
        assert after == want, f"the fenced region is not the region of the {oracle}"
        event(f"oracle: {oracle}")
        event(f"facts: {'none' if not facts else 'some'}; fenced members: {len(set(fenced) & set(before))}")


# G10: hidden data, and facts about what a region hides, never change a result -----------------------------


def _pointers(
    members: Sequence[str], hidden: Sequence[str], rng: random.Random
) -> tuple[list[LifeFact], list[LifeFact]]:
    """Member facts that point at an item: in store A at a hidden one, in store B at one that does not
    exist. Spec 13.3: both must read exactly as each other (and as no pointer at all)."""
    a: list[LifeFact] = []
    b: list[LifeFact] = []
    for n, subject in enumerate(rng.sample(list(members), min(4, len(members)))):
        target = rng.choice(list(hidden))
        field, op = rng.choice([("replaced_by", "set"), ("conflict", "add"), ("same_as", "set")])
        a.append(LifeFact(subject, field, op, target))
        b.append(LifeFact(subject, field, op, _missing(target, n)))
    return a, b


def _about_hidden(
    nodes: dict[str, Node], hidden: Sequence[str], members: Sequence[str], rng: random.Random
) -> list[LifeFact]:
    """Facts whose subject the region hides: every field, values naming members, hidden items and words."""
    out: list[LifeFact] = []
    for subject in hidden:
        props = nodes[subject][1] if subject in nodes else {}
        name = next((str(v) for v in props.values() if isinstance(v, str)), subject)
        other = rng.choice(list(members) or [subject])
        out += [
            LifeFact(subject, "status", "set", rng.choice(["outdated", "live"])),
            LifeFact(subject, "alias", "add", name),  # an alias that is a hidden item's own name
            LifeFact(subject, "replaced_by", "set", other),
            LifeFact(subject, "conflict", "add", other),
            LifeFact(subject, "same_as", "set", other),
            LifeFact(subject, "pin", "set", name),
            LifeFact(subject, "tier", "set", "truth"),
            LifeFact(subject, "tag", "add", rng.choice(VOCAB)),
        ]
    return out


def _brief_lines(path: Path, scope_path: Path, home: Home, texts: Sequence[str]) -> list[str]:
    grant = grant_for_store(home, path, agent="life", scope_path=scope_path, ttl_seconds=600, brief=True)
    lines: list[str] = []
    with _counted()(), Edgewise.open(path, grant=grant, home=home) as ew:
        for text in texts:
            try:
                result = ew.brief(text, session=ew.start("life"))
                lines.append(f"brief\n{render(result)}\n{result.model_dump_json()}")
            except EdgewiseError as err:
                lines.append(f"brief refused: {err}")
    return lines


@PROPERTY
@given(
    world=graphs().flatmap(lambda g: st.tuples(st.just(g), scope_texts(g[0]))),
    ops=calls,
    seed=st.integers(0, 2**32 - 1),
    changes=st.integers(0, 12),
    way=st.sampled_from(WAYS),
)
def test_g10_what_a_region_hides_never_changes_a_result(
    world: tuple[tuple[dict[str, Node], set[Edge]], str], ops: list[Op], seed: int, changes: int, way: str
) -> None:
    """Store A: the region's hidden data rewritten (the G8 rewrite), facts about every hidden item, and
    member facts pointing at hidden items. Store B: the same world untouched, with the same member facts
    pointing at ids that do not exist. Every call, and a brief per question, must be byte identical."""
    (nodes, edges), scope_text = world
    rng = random.Random(seed)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        world_path = _small_world(root / "world.rl", nodes, edges)
        scope_path = root / "scope.toml"
        scope_path.write_text(scope_text)
        try:
            grant_for_store(
                Home(root / "home-0"), world_path, agent="life", scope_path=scope_path, ttl_seconds=600
            )
        except RegionError:
            event("region refused: a start node is excluded")
            return
        scope = compile_scope(Scope.from_toml(scope_text), SCHEMA)
        with Store.open(world_path, read_only=True) as store:
            found = region.load(store, scope.region_id)
            assert found is not None
            members = sorted(region.members(store, found.id))
        hidden = sorted(set(nodes) - set(members))
        a, b = root / "a.rl", root / "b.rl"
        shutil.copyfile(world_path, a)
        shutil.copyfile(world_path, b)
        added = _hide_changes(a, scope, rng, VOCAB, changes)[0] if changes else []
        own = [LifeFact(m, "status", "set", "outdated") for m in rng.sample(members, min(2, len(members)))]
        own += [LifeFact(m, "alias", "add", rng.choice(VOCAB)) for m in members[:2]]
        point_a, point_b = _pointers(members, hidden, rng) if hidden and members else ([], [])
        _plant(a, "g10", [*own, *point_a, *_about_hidden(nodes, hidden, members, rng)])
        _plant(b, "g10", [*own, *point_b])
        pool = sorted({*nodes, *added})
        texts = [" ".join(VOCAB), *(op[1] for op in ops if op[0] == "find")][:3]
        ops = [("find", " ".join(VOCAB), None, 6), *ops]
        old = _transcript(a, scope_path, Home(root / "home-a"), ops, pool, way)[0]
        new = _transcript(b, scope_path, Home(root / "home-b"), ops, pool, way)[0]
        for i, (x, y) in enumerate(zip(old, new, strict=True)):
            assert x == y, f"call {i} ({ops[i][0]}) differs between the hidden store and the clean one"
        with _fusing(way):
            assert _brief_lines(a, scope_path, Home(root / "brief-a"), texts) == _brief_lines(
                b, scope_path, Home(root / "brief-b"), texts
            )
        event(f"hidden items: {'none' if not hidden else 'some'}; member pointers: {len(point_a)}")


# G11: agent A's work never changes agent B's outputs -------------------------------------------------------


def _play(
    ew: Edgewise, state: dict[str, Any], ops: Sequence[Op], pool: Sequence[str], lines: list[str]
) -> None:
    """Run ``ops`` as ``_transcript`` does, keeping the session and answers in ``state`` between calls."""

    def chosen(choice: tuple[bool, int]) -> str:
        from_seen, i = choice
        seen = sorted(state["session"].seen)
        return seen[i % len(seen)] if from_seen and seen else pool[i % len(pool)]

    for op in ops:
        kind = op[0]
        s = state["session"]
        try:
            result: Any
            if kind == "find":
                result = ew.find(op[1], labels=op[2], k=op[3], session=s)
            elif kind == "walk":
                result = ew.walk(chosen(op[1]), types=op[2], session=s)
            elif kind == "walk-goal":
                result = ew.walk(chosen(op[1]), goal=op[2], k=op[3], session=s)
            elif kind == "path":
                result = ew.path(chosen(op[1]), chosen(op[2]), max_hops=op[3], types=op[4], session=s)
            elif kind == "answer":
                result = ew.answer("What the region says.", [chosen(p) for p in op[1]], session=s)
                state["answers"].append(result.answer_id)
                state["session"] = ew.start("life")
            else:
                answers = state["answers"]
                result = ew.why(answers[op[1] % len(answers)] if answers else "0" * 16)
            lines.append(f"{kind}\n{render(result)}\n{result.model_dump_json()}")
        except EdgewiseError as err:
            lines.append(f"{kind} refused: {err}")


def _propose_all(home: Home, store_path: Path, agent: str, ids: Sequence[str]) -> int:
    """With the lifecycle package: agent A proposes everything it may, on every id (all inert)."""
    try:
        life = importlib.import_module("edgewise.lifecycle")
    except ImportError:
        return 0
    with Store.open(store_path, read_only=True) as store:
        store_id = store.meta.store_id
    made = 0
    for n, subject in enumerate(ids):
        for field, value in (
            ("status", "outdated"),
            ("tag", "ops"),
            ("alias", f"alias {n}"),
            ("replaced_by", ids[0]),
        ):
            try:
                life.propose(home, store_id, agent, subject, field, value)
                made += 1
            except (life.ProposalRefused, life.LifecycleError):
                pass
    return made


@settings(PROPERTY, max_examples=max(10, EXAMPLES // 2))
@given(
    world=graphs().flatmap(lambda g: st.tuples(st.just(g), scope_texts(g[0]), scope_texts(g[0]))),
    b_ops=calls,
    a_ops=calls,
    split=st.integers(0, 12),
)
def test_g11_one_agents_work_never_changes_anothers(
    world: tuple[tuple[dict[str, Node], set[Edge]], str, str], b_ops: list[Op], a_ops: list[Op], split: int
) -> None:
    """B alone, then B again while A, under its own scope and grant on the same store and home, writes its
    region into the store, runs its own calls between B's (B's session open throughout) and proposes facts
    on every id. B's every result must be the same."""
    (nodes, edges), b_scope, a_scope = world
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        world_path = _small_world(root / "world.rl", nodes, edges)
        (root / "b.toml").write_text(b_scope)
        (root / "a.toml").write_text(a_scope.replace('id = "random"', 'id = "random-a"'))
        alone, shared = root / "alone.rl", root / "shared.rl"
        shutil.copyfile(world_path, alone)
        shutil.copyfile(world_path, shared)
        h0, h1 = Home(root / "home-0"), Home(root / "home-1")
        try:
            b0 = grant_for_store(h0, alone, agent="agent-b", scope_path=root / "b.toml", ttl_seconds=600)
            a1 = grant_for_store(h1, shared, agent="agent-a", scope_path=root / "a.toml", ttl_seconds=600)
            b1 = grant_for_store(h1, shared, agent="agent-b", scope_path=root / "b.toml", ttl_seconds=600)
        except RegionError:
            event("a region was refused: a start node is excluded")
            return
        pool = sorted(nodes)
        ops = [("find", " ".join(VOCAB), None, 6), *b_ops]
        cut = min(split, len(ops))

        want: list[str] = []
        b_ids = _counted()
        with b_ids(), Edgewise.open(alone, grant=b0, home=h0) as ew:
            state: dict[str, Any] = {"session": ew.start("life"), "answers": []}
            _play(ew, state, ops, pool, want)

        got: list[str] = []
        b_ids, a_ids = _counted(), _counted(1 << 40)
        with Edgewise.open(shared, grant=b1, home=h1) as ew_b:
            with b_ids():
                state = {"session": ew_b.start("life"), "answers": []}
                _play(ew_b, state, ops[:cut], pool, got)
            with a_ids(), Edgewise.open(shared, grant=a1, home=h1) as ew_a:
                a_state: dict[str, Any] = {"session": ew_a.start("life"), "answers": []}
                _play(ew_a, a_state, [("find", " ".join(VOCAB), None, 6), *a_ops], pool, [])
                proposed = _propose_all(h1, shared, "agent-a", sorted(a_state["session"].seen))
            with b_ids():
                _play(ew_b, state, ops[cut:], pool, got)
        assert len(got) == len(want)
        for i, (x, y) in enumerate(zip(want, got, strict=True)):
            assert x == y, f"B's call {i} ({ops[i][0]}) changed with A's work"
        event(f"A proposed: {'yes' if proposed else 'no'}")


# G9, G10 and the leak sweep on world v2 ---------------------------------------------------------------------


@pytest.fixture(scope="module")
def crew_scope() -> Path:
    return Path(F.v2_scopes()["crew"])


@pytest.fixture(scope="module")
def swept(v2_store_path: Path, crew_scope: Path, tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    """World v2 with every lifecycle canary planted, swept under the crew region."""
    tmp = tmp_path_factory.mktemp("life-sweep")
    store = tmp / "v2.rl"
    shutil.copyfile(v2_store_path, store)
    with Store.open(store, read_only=True) as st_:
        scope = compile_scope(Scope.load(crew_scope), st_.schema)
    before = _members(store, scope)
    canaries = leaks.life_canaries(store, frozenset(before))
    planted = leaks.plant_life(store, canaries)
    after = _members(store, scope)
    sweep = leaks.sweep_life(store, crew_scope, Home(tmp / "home"), canaries, out=tmp / "out")
    return {
        "store": store,
        "canaries": canaries,
        "planted": planted,
        "before": before,
        "after": after,
        "sweep": sweep,
        "tmp": tmp,
    }


def test_lifecycle_canaries_never_leak_on_world_v2(swept: dict[str, Any]) -> None:
    """Spec 13.3 leak sweep rows (front-matter redirect text, the private folder) and every canary: no
    hidden id or canary text in any result, text, export, notes file or receipt; every seed reached; every
    hidden id refused word for word as a missing one is (G4)."""
    sw = swept["sweep"]
    facts, fenced = swept["planted"]
    assert facts >= 10
    assert fenced >= 1
    assert [(leak.tool, leak.where, leak.call) for leak in sw.leaks] == []
    assert sw.missed == [], "seeds the sweep never reached, so their canaries were not exercised"
    assert set(sw.calls) >= {"find", "brief", "walk", "path", "answer", "why"}
    assert sw.uniform > 0
    assert sum(sw.refused.values()) >= sw.uniform
    assert sw.scanned["export nodes"] > 0
    assert sw.scanned["notes files"] > 0
    assert sw.scanned["receipts"] > 0


def test_planted_lifecycle_data_never_moves_the_crew_region(swept: dict[str, Any]) -> None:
    """G9 on world v2: every canary's facts leave the crew region as it was; its fences only subtract."""
    before, after = swept["before"], swept["after"]
    fenced = {i for c in swept["canaries"] for i in c.fenced}
    assert fenced & set(before), "the private-folder canary fences no crew member, so it proves nothing"
    if _region_reads_fences():
        assert after == {i: d for i, d in before.items() if i not in fenced}
    else:
        assert after == before


@pytest.mark.parametrize("form", ["id", "text"])
def test_the_lifecycle_sweep_catches_a_planted_leak(
    swept: dict[str, Any], crew_scope: Path, monkeypatch: pytest.MonkeyPatch, form: str
) -> None:
    """Control: a renderer that prints one hidden canary id (or one canary word) is caught."""

    def token(c: LifeCanary) -> str | None:
        return next((t for t in c.forbidden_text if any(w in t.lower() for w in leaks.LIFE_TOKENS)), None)

    canaries = [c for c in swept["canaries"] if not c.needs_lifecycle and c.forbidden_ids and token(c)]
    assert canaries, "no canary carries both a hidden id and a canary word"
    canary = canaries[0]
    planted = canary.forbidden_ids[0] if form == "id" else token(canary)
    real = leaks.render
    monkeypatch.setattr(leaks, "render", lambda result: f"{real(result)}\nsee also {planted}")
    tmp = swept["tmp"] / f"control-{form}"
    sw = leaks.sweep_life(swept["store"], crew_scope, Home(tmp / "home"), [canary], out=tmp / "out")
    assert sw.leaks, "the sweep missed a leak it was built to catch"
    assert {leak.where for leak in sw.leaks} == {"text"}


def test_g10_facts_about_hidden_items_change_nothing_on_world_v2(
    v2_store_path: Path, crew_scope: Path, tmp_path: Path
) -> None:
    """World v2 with facts about two hundred items the crew region hides (every field, values naming
    members, hidden items and hidden names): every crew brief and call is the one frozen at a3d0bb5."""
    frozen_briefs = json.loads((F.GOLDEN / "briefs-dev-v2.json").read_text(encoding="utf-8"))
    frozen = json.loads((F.GOLDEN / "life-freeze-v2.json").read_text(encoding="utf-8"))
    sha, questions = F.dev_questions()
    assert sha == frozen_briefs["questions"]["sha256"]
    store = tmp_path / "v2.rl"
    shutil.copyfile(v2_store_path, store)
    with Store.open(store, read_only=True) as st_:
        scope = compile_scope(Scope.load(crew_scope), st_.schema)
        props = {
            str(r["id"]): (label, dict(r["p"]))
            for label in sorted(st_.schema.labels)
            for r in st_.run(f"MATCH (n:{label}) RETURN n._id AS id, n {{.*}} AS p")
        }
    members = sorted(_members(store, scope))
    rng = random.Random(7)
    hidden = rng.sample(sorted(set(props) - set(members)), 200)
    _plant(store, "g10-v2", _about_hidden(props, hidden, members, rng))
    got = F.world_briefs(store, questions)
    want = frozen_briefs["worlds"]["hashed"]
    assert [k for k in want["crew"] if want["crew"][k] != got["crew"].get(k)] == []
    calls_now = F.v2_call_digests(store, questions)
    crew_want = {k: v for k, v in frozen["v2"]["tools"]["calls"].items() if k.startswith("crew/")}
    crew_got = {k: v for k, v in calls_now["calls"].items() if k.startswith("crew/")}
    assert list(F._diff("crew calls", crew_want, crew_got)) == []
    assert calls_now["receipts"]["crew"] == frozen["v2"]["tools"]["receipts"]["crew"]


# G13: a shortcut exists only where every step it skips is walkable -----------------------------------------

_ARROW = re.compile(r"(<?)-([A-Z][A-Z0-9_]*)-(>?)")


def parse_pattern(pattern: str) -> tuple[list[str], list[tuple[str, Direction]]]:
    """``Person -MEMBER_OF-> Project <-IN_PROJECT- Ticket`` as labels and (type, direction) steps."""
    tokens = pattern.split()
    if len(tokens) < 3 or len(tokens) % 2 == 0:
        raise ValueError(f"not a pattern: {pattern!r}")
    steps: list[tuple[str, Direction]] = []
    for arrow in tokens[1::2]:
        m = _ARROW.fullmatch(arrow)
        if m is None or bool(m.group(1)) == bool(m.group(3)):
            raise ValueError(f"not a step: {arrow!r}")
        steps.append((m.group(2), "out" if m.group(3) else "in"))
    return tokens[0::2], steps


def _walkable(
    a: str,
    step: tuple[str, Direction],
    b: str,
    nodes: dict[str, Node],
    edges: set[Edge],
    scope: CompiledScope,
) -> bool:
    rel, direction = step
    link = (a, rel, b) if direction == "out" else (b, rel, a)
    return link in edges and scope.edge_ok(rel, direction, nodes[a][0], nodes[b][0])


def shortcut_oracle(
    pattern: str, nodes: dict[str, Node], edges: set[Edge], scope: CompiledScope, members: set[str]
) -> set[tuple[str, str]]:
    """Every (first, last) pair the pattern may join, by brute force over every sequence of members: each
    node a member of the step's label, each step a link that exists and that the scope lets an agent walk,
    in that direction, between those labels."""
    labels, steps = parse_pattern(pattern)
    pools = [sorted(i for i in members if nodes[i][0] == label) for label in labels]
    return {
        (seq[0], seq[-1])
        for seq in itertools.product(*pools)
        if all(_walkable(seq[k], steps[k], seq[k + 1], nodes, edges, scope) for k in range(len(steps)))
    }


def _test_world() -> tuple[dict[str, Node], set[Edge]]:
    nodes: dict[str, Node] = {}
    for label, rows in NODES.items():
        key = SCHEMA.label(label).key
        nodes |= {f"{label}:{row[key]}": (label, row) for row in rows}
    return nodes, {(a, rel, b) for rel, pairs in EDGES.items() for a, b in pairs}


def _scope(labels: Sequence[str], links: dict[str, str]) -> CompiledScope:
    lines = ['id = "g13"', f"labels = {json.dumps(list(labels))}", "", "[relationships]"]
    lines += [f'{rel} = "{how}"' for rel, how in links.items()]
    return compile_scope(Scope.from_toml("\n".join(lines) + "\n"), SCHEMA)


SAME_PROJECT = "Ticket -IN_PROJECT-> Project <-IN_PROJECT- Ticket"
ALL_LABELS = ("Project", "Person", "Ticket", "Decision", "Doc", "Commit")


def test_g13_the_oracle_joins_only_walkable_chains() -> None:
    """The oracle itself, on the test world, against pairs worked out by hand."""
    nodes, edges = _test_world()
    atl = {"Ticket:ATL-1", "Ticket:ATL-2", "Ticket:ATL-5"}
    bcn = {"Ticket:BCN-3", "Ticket:BCN-4"}
    everyone = set(nodes)
    both = _scope(ALL_LABELS, {"IN_PROJECT": "both"})
    assert shortcut_oracle(SAME_PROJECT, nodes, edges, both, everyone) == {
        *itertools.product(atl, atl),
        *itertools.product(bcn, bcn),
    }
    # The middle is hidden: no ATL pair, however the ends are shown.
    assert shortcut_oracle(SAME_PROJECT, nodes, edges, both, everyone - {"Project:ATL"}) == set(
        itertools.product(bcn, bcn)
    )
    # The second step walks IN_PROJECT backwards, which an "out" scope does not allow.
    assert (
        shortcut_oracle(SAME_PROJECT, nodes, edges, _scope(ALL_LABELS, {"IN_PROJECT": "out"}), everyone)
        == set()
    )
    # The middle label is not in the scope.
    no_projects = _scope([x for x in ALL_LABELS if x != "Project"], {"IN_PROJECT": "both"})
    assert (
        shortcut_oracle(SAME_PROJECT, nodes, edges, no_projects, everyone - {"Project:ATL", "Project:BCN"})
        == set()
    )
    # A link type the scope does not show.
    assert (
        shortcut_oracle(SAME_PROJECT, nodes, edges, _scope(ALL_LABELS, {"BLOCKS": "both"}), everyone) == set()
    )
    # Three steps: a commit, the ticket it fixes, that ticket's project.
    three = "Commit -FIXES-> Ticket -IN_PROJECT-> Project"
    links = {"FIXES": "both", "IN_PROJECT": "both"}
    assert shortcut_oracle(three, nodes, edges, _scope(ALL_LABELS, links), everyone) == {
        ("Commit:a1b2c3d", "Project:ATL")
    }
    assert (
        shortcut_oracle(three, nodes, edges, _scope(ALL_LABELS, links), everyone - {"Ticket:ATL-1"}) == set()
    )
    for bad in ("Ticket", "Ticket -IN_PROJECT- Project", "Ticket <-IN_PROJECT-> Project", "Ticket -X->"):
        with pytest.raises(ValueError):
            parse_pattern(bad)


def test_g13_shortcuts_never_join_more_than_the_oracle() -> None:
    """Every shortcut entry the product builds, for random patterns, regions and scopes on the test world,
    is a pair the oracle joins (spec 9 and G13)."""
    _life()
    shortcuts = pytest.importorskip(
        "edgewise.lifecycle.shortcuts", reason="needs the shortcut builder (spec section 9, lane F)"
    )
    pairs = getattr(shortcuts, "pairs", None)
    if pairs is None:
        pytest.skip(
            "needs edgewise.lifecycle.shortcuts.pairs(store, scope, members, pattern) -> set of pairs"
        )
    nodes, edges = _test_world()
    rng = random.Random(13)
    patterns = [
        SAME_PROJECT,
        "Commit -FIXES-> Ticket -IN_PROJECT-> Project",
        "Person <-ASSIGNED_TO- Ticket -IN_PROJECT-> Project",
    ]
    with tempfile.TemporaryDirectory() as tmp:
        path = build_store(Path(tmp) / "w.rl")
        with Store.open(path, read_only=True) as store:
            for case in range(60):
                links = {rel: rng.choice(["out", "in", "both"]) for rel in rng.sample(sorted(EDGES), 4)}
                scope = _scope(rng.sample(ALL_LABELS, rng.randint(2, 6)), links)
                members = {i for i in nodes if nodes[i][0] in scope.labels and rng.random() < 0.8}
                for pattern in patterns:
                    got = set(pairs(store, scope, frozenset(members), pattern))
                    want = (
                        shortcut_oracle(pattern, nodes, edges, scope, members)
                        if set(parse_pattern(pattern)[0]) <= set(scope.labels)
                        else set()
                    )
                    assert got <= want, f"case {case}: {pattern} joins pairs a walk cannot"


# Lifecycle facts, resolved: the attack table rows (spec 13.3) ----------------------------------------------

REGION_ID = "atl@life-security"
MEMBERS = frozenset({"Project:ATL", "Ticket:ATL-1", "Ticket:ATL-2", "Ticket:ATL-5", "Doc:docs/export.md"})
HIDDEN = "Ticket:BCN-3"
NOWHERE = "Ticket:NOPE-9"
RULES_ACTOR = "a" * 64


def _f(
    life: ModuleType,
    source: str,
    subject: str,
    field: str,
    value: str = "",
    *,
    seq: int = 1,
    origin: str = "",
    actor: str = "",
    op: str = "",
) -> Any:
    """One fact as each source writes it."""
    who = (
        actor
        or {
            "owner": "owner",
            "rule": f"{RULES_ACTOR}:{seq}",
            "note": "notes/n.md",
            "agent": "agent-a",
            "export": "owner",
        }[source]
    )
    where = origin or {"rule": "home", "note": who}.get(source, "")
    return life.Fact(
        seq=seq, source=source, actor=who, subject=subject, field=field,
        op=op or ("add" if field in life.MULTI else "set"), value=value, origin=where,
    )  # fmt: skip


def _view(life: ModuleType, facts: Sequence[Any], members: frozenset[str] = MEMBERS, **kwargs: Any) -> Any:
    return life.compute(REGION_ID, members, list(facts), life.as_of_instant(AS_OF), **kwargs)


def _same(*views: Any) -> bool:
    return len({v.life_digest for v in views}) == 1 and len({v.to_json() for v in views}) == 1


def test_facts_about_non_members_resolve_to_the_empty_view() -> None:
    life = _resolver()
    facts = [
        _f(life, src, HIDDEN, "status", "outdated", seq=n)
        for n, src in enumerate(("note", "rule", "owner"), 1)
    ]
    facts += [
        _f(life, "owner", HIDDEN, "pin", "csv export", seq=4),
        _f(life, "owner", HIDDEN, "tier", "truth", seq=5),
    ]
    assert _view(life, facts) is life.LifeView.EMPTY


def test_redirect_hidden_target() -> None:
    """``v1`` replaced by a hidden item reads exactly as no successor and as one that does not exist."""
    life = _resolver()
    v1 = _f(life, "note", "Ticket:ATL-5", "status", "outdated")
    views = [_view(life, [v1])] + [
        _view(life, [v1, _f(life, "note", "Ticket:ATL-5", "replaced_by", t, seq=2)])
        for t in (HIDDEN, NOWHERE)
    ]
    for v in views:
        assert v.is_outdated("Ticket:ATL-5")
        assert v.successor("Ticket:ATL-5") is None
    assert _same(*views)
    control = _view(life, [v1, _f(life, "note", "Ticket:ATL-5", "replaced_by", "Ticket:ATL-1", seq=2)])
    assert control.successor("Ticket:ATL-5").to == "Ticket:ATL-1"


def test_redirect_hidden_target_byte_compare_three_stores(tmp_path: Path) -> None:
    """The same through the walker: a brief, a find and a walk read byte for byte the same on three stores
    (hidden successor, none, one that does not exist), and differ from a store with no facts."""
    _resolver()
    _walker_reads_life()
    scope_path = tmp_path / "atl.toml"
    scope_path.write_text(ATL_SCOPE)
    outs = []
    for name, target in (("hidden", HIDDEN), ("none", None), ("nowhere", NOWHERE), ("bare", "")):
        path = build_store(tmp_path / f"{name}.rl")
        facts = [] if target == "" else [LifeFact("Ticket:ATL-5", "status", "set", "outdated")]
        if target:
            facts.append(LifeFact("Ticket:ATL-5", "replaced_by", "set", target))
        _plant(path, "redirect", facts)
        outs.append(_atl_transcript(path, scope_path, Home(tmp_path / f"home-{name}")))
    assert outs[0] == outs[1] == outs[2]
    assert outs[0] != outs[3], "the facts were not read, so the comparison proves nothing"


ATL_SCOPE = """id = "atl"
labels = ["Project", "Ticket", "Doc"]

[region]
start = ["Project:ATL"]
depth = 1

[relationships]
IN_PROJECT = "both"
REFERENCES = "both"
DUPLICATES = "both"
BLOCKS = "both"

[properties]
Ticket = ["key", "title", "status"]
"""


def _atl_transcript(path: Path, scope_path: Path, home: Home) -> list[str]:
    grant = grant_for_store(home, path, agent="life", scope_path=scope_path, ttl_seconds=600, brief=True)
    lines: list[str] = []
    with _counted()(), Edgewise.open(path, grant=grant, home=home) as ew:
        s = ew.start("life")
        for call in (
            lambda: ew.brief("CSV export never finishes", session=s),
            lambda: ew.find("CSV export never finishes timeout", k=6, session=s),
            lambda: ew.walk("Project:ATL", session=s),
            lambda: ew.walk("Ticket:ATL-1", session=s),
        ):
            try:
                result: Any = call()
                lines.append(f"{render(result)}\n{result.model_dump_json()}")
            except EdgewiseError as err:
                lines.append(f"refused: {err}")
    return lines


def _redirects(life: ModuleType, *links: tuple[str, str]) -> list[Any]:
    """Note facts: each ``(old, new)`` outdates ``old`` and points it at ``new``."""
    out: list[Any] = []
    for old, new in links:
        out.append(_f(life, "note", old, "status", "outdated", seq=len(out) + 1))
        out.append(_f(life, "note", old, "replaced_by", new, seq=len(out) + 1))
    return out


def test_redirect_hidden_middle() -> None:
    """``v1 -> v2 (hidden) -> v3 (visible)``: the chain never steps onto a non-member."""
    life = _resolver()
    jump = _view(life, _redirects(life, ("Ticket:ATL-5", HIDDEN), (HIDDEN, "Ticket:ATL-1")))
    nowhere = _view(life, _redirects(life, ("Ticket:ATL-5", NOWHERE)))
    bare = _view(life, [_f(life, "note", "Ticket:ATL-5", "status", "outdated")])
    assert jump.successor("Ticket:ATL-5") is None
    assert _same(jump, nowhere, bare)
    members = _view(
        life, _redirects(life, ("Ticket:ATL-5", "Ticket:ATL-2"), ("Ticket:ATL-2", "Ticket:ATL-1"))
    )
    assert members.successor("Ticket:ATL-5").to == "Ticket:ATL-1"


def test_redirect_loops_and_long_chains_end_at_the_cap() -> None:
    """A loop has no successor; a 10,000-long chain is cut at the cap (16 by default), quickly."""
    life = _resolver()
    cap = life.LifeSettings().redirect_max_steps
    assert cap == 16
    loop = [
        _f(life, "note", "Ticket:ATL-1", "status", "outdated", seq=1),
        _f(life, "note", "Ticket:ATL-1", "replaced_by", "Ticket:ATL-2", seq=2),
        _f(life, "note", "Ticket:ATL-2", "status", "outdated", seq=3),
        _f(life, "note", "Ticket:ATL-2", "replaced_by", "Ticket:ATL-1", seq=4),
    ]
    v = _view(life, loop)
    assert v.successor("Ticket:ATL-1") is None
    assert v.successor("Ticket:ATL-2") is None
    n = 10_000
    chain_ids = [f"Doc:chain/{i:05d}.md" for i in range(n + 1)]
    facts = []
    for i in range(n):
        facts += [
            _f(life, "note", chain_ids[i], "status", "outdated", seq=2 * i + 1),
            _f(life, "note", chain_ids[i], "replaced_by", chain_ids[i + 1], seq=2 * i + 2),
        ]
    started = time.perf_counter()
    long = _view(life, facts, members=frozenset(chain_ids))
    assert time.perf_counter() - started < 10
    assert long.successor(chain_ids[0]) is None
    assert long.successor(chain_ids[n - cap]).to == chain_ids[n]
    assert long.successor(chain_ids[n - cap - 1]) is None


def test_conflict_hidden() -> None:
    """A conflict with a hidden item reads as no conflict, and as one with an item that does not exist."""
    life = _resolver()
    views = [_view(life, [])] + [
        _view(life, [_f(life, "note", "Ticket:ATL-1", "conflict", t)]) for t in (HIDDEN, NOWHERE)
    ]
    views.append(_view(life, [_f(life, "note", HIDDEN, "conflict", "Ticket:ATL-1")]))
    assert all(v.conflicts == () for v in views)
    assert _same(*views)
    both = _view(life, [_f(life, "note", "Ticket:ATL-1", "conflict", "Ticket:ATL-2")])
    assert both.conflicts == (("Ticket:ATL-1", "Ticket:ATL-2"),)


def test_same_as_across_regions_leaves_the_visible_item_alone() -> None:
    life = _resolver()
    across = _view(
        life,
        [
            _f(life, "note", "Ticket:ATL-1", "same_as", HIDDEN),
            _f(life, "note", HIDDEN, "same_as", "Ticket:ATL-2", seq=2),
        ],
    )
    assert across.canonical("Ticket:ATL-1") == "Ticket:ATL-1"
    assert dict(across.same_as) == {}
    assert _same(across, _view(life, []))
    inside = _view(life, [_f(life, "note", "Ticket:ATL-5", "same_as", "Ticket:ATL-1")])
    assert inside.canonical("Ticket:ATL-5") == "Ticket:ATL-1"


def test_aliases_name_members_only() -> None:
    """An alias for a hidden person, or one that is a hidden item's title, is not in the lexicon."""
    life = _resolver()
    hidden_alias = _view(
        life,
        [
            _f(life, "note", "Person:kofi", "alias", "Kofi"),
            _f(life, "note", HIDDEN, "alias", "Login fails after password reset", seq=2),
        ],
    )
    assert _same(hidden_alias, _view(life, []))
    own = _view(life, [_f(life, "note", "Ticket:ATL-1", "alias", "the timeout")])
    assert set(own.aliases)
    assert all(set(ids) <= MEMBERS for ids in own.aliases.values())


@pytest.mark.parametrize(
    ("sources", "outdated"),
    [
        ((("note", "outdated"),), True),
        ((("note", "outdated"), ("rule", "live")), False),
        ((("rule", "outdated"), ("owner", "live")), False),
        ((("owner", "outdated"), ("rule", "live"), ("note", "live")), True),
        ((("agent", "outdated"),), False),
        ((("note", "live"), ("agent", "outdated")), False),
    ],
)
def test_g12_only_the_owner_raises_rank_status(sources: tuple[tuple[str, str], ...], outdated: bool) -> None:
    """Owner over rule over note; an agent's word never counts (G12, spec 2.3)."""
    life = _resolver()
    facts = [
        _f(life, src, "Ticket:ATL-1", "status", value, seq=n) for n, (src, value) in enumerate(sources, 1)
    ]
    assert _view(life, facts).is_outdated("Ticket:ATL-1") is outdated


def test_g12_an_export_fact_weighs_its_actor_and_an_agent_actor_nothing() -> None:
    life = _resolver()
    assert _view(life, [_f(life, "export", "Ticket:ATL-1", "status", "outdated", actor="owner")]).is_outdated(
        "Ticket:ATL-1"
    )
    assert (
        _view(life, [_f(life, "export", "Ticket:ATL-1", "status", "outdated", actor="agent")])
        is life.LifeView.EMPTY
    )
    assert (
        _view(
            life,
            [
                _f(life, "agent", "Ticket:ATL-1", "tier", "truth"),
                _f(life, "agent", "Doc:docs/export.md", "pin", "csv export", seq=2),
            ],
        )
        is life.LifeView.EMPTY
    )


def test_folder_rules_narrow_only() -> None:
    """A folder's own rules file can outdate, never un-outdate, badge truth, pin, shortcut or add a lens;
    the same lines from the owner's home file do take effect (the control)."""
    life = _resolver()
    base = [_f(life, "note", "Ticket:ATL-2", "status", "outdated")]

    def widening(origin: str) -> list[Any]:
        return [
            _f(life, "rule", "Ticket:ATL-2", "status", "live", seq=1, origin=origin),
            _f(life, "rule", "Ticket:ATL-1", "tier", "truth", seq=2, origin=origin),
            _f(life, "rule", "Doc:docs/export.md", "pin", "csv export", seq=3, origin=origin),
            _f(life, "rule", "Ticket:ATL-1", "lens", "ops", seq=4, origin=origin),
            _f(life, "rule", "~shortcut:same-project", "shortcut", SAME_PROJECT, seq=5, origin=origin),
        ]

    folder = _view(life, [*base, *widening("folder:vault")])
    assert _same(folder, _view(life, base))
    assert folder.is_outdated("Ticket:ATL-2")
    home = _view(life, [*base, *widening("home")])
    assert not home.is_outdated("Ticket:ATL-2")
    assert dict(home.tier) == {"Ticket:ATL-1": "truth"}
    narrowing = _view(life, [_f(life, "rule", "Ticket:ATL-1", "status", "outdated", origin="folder:vault")])
    assert narrowing.is_outdated("Ticket:ATL-1")


def test_a_planted_or_damaged_store_fact_is_refused() -> None:
    """Only note and export facts live in a store, each with its own digest; anything else fails closed."""
    life = _life()
    good = _f(life, "note", "Ticket:ATL-1", "status", "outdated")
    props = good.store_props()
    back = life.Fact.from_store_props(props)
    assert (back.source, back.subject, back.field, back.value) == (
        "note",
        "Ticket:ATL-1",
        "status",
        "outdated",
    )
    for change in ({"source": "owner"}, {"value": "live"}, {"digest": "0" * 64}, {"subject": HIDDEN}):
        with pytest.raises(life.FactError):
            life.Fact.from_store_props({**props, **change})
    with pytest.raises(life.FactError):
        _f(life, "owner", "Ticket:ATL-1", "status", "live").store_props()


# The rules engine evaluates per region (spec 3.5) -----------------------------------------------------------


def _rules_world(tmp: Path) -> tuple[Path, Home, str]:
    path = build_store(tmp / "w.rl", changes={"Ticket:ATL-1": {"body": "This export path is deprecated."}})
    with Store.open(path, read_only=True) as store:
        return path, Home(tmp / "home"), store.meta.store_id


def _evaluate_line(path: Path, home: Home, store_id: str, scope_text: str, line: str) -> list[Any]:
    life = _resolver()
    rules = pytest.importorskip("edgewise.lifecycle.rules", reason="needs the rules engine (spec section 3)")
    scope_path = home.root.parent / "scope.toml"
    scope_path.write_text(scope_text)
    grant_for_store(home, path, agent="life", scope_path=scope_path, ttl_seconds=600)
    life.record_rules(home, store_id, {"home": line + "\n"}, added=[1])
    applied = life.applied_rules(home, store_id)
    with Store.open(path, read_only=True) as store:
        scope = compile_scope(Scope.from_toml(scope_text), store.schema)
        ctx = life.RegionContext.open(store, scope)
        return list(rules.evaluate(applied, ctx, {}, life.as_of_instant(AS_OF)))


def test_rules_hidden_property(tmp_path: Path) -> None:
    """``outdated where body contains "deprecated"`` matches nothing where the scope hides ``body``."""
    line = 'outdated where body contains "deprecated"'
    path, home, sid = _rules_world(tmp_path / "hidden")
    assert _evaluate_line(path, home, sid, ATL_SCOPE, line) == []
    path, home, sid = _rules_world(tmp_path / "shown")
    shown = ATL_SCOPE.replace(
        'Ticket = ["key", "title", "status"]', 'Ticket = ["key", "title", "status", "body"]'
    )
    assert {f.subject for f in _evaluate_line(path, home, sid, shown, line)} == {"Ticket:ATL-1"}


def test_rules_hidden_project(tmp_path: Path) -> None:
    """``outdated project BCN`` matches nothing in a region where ``Project:BCN`` is not a member."""
    line = "outdated project BCN"
    path, home, sid = _rules_world(tmp_path / "hidden")
    assert _evaluate_line(path, home, sid, ATL_SCOPE, line) == []
    path, home, sid = _rules_world(tmp_path / "shown")
    everything = 'id = "all"\nlabels = ["Project", "Ticket", "Doc"]\n\n[relationships]\nIN_PROJECT = "both"\n'
    assert {f.subject for f in _evaluate_line(path, home, sid, everything, line)} >= {
        "Ticket:BCN-3",
        "Ticket:BCN-4",
    }


# Proposals are inert; the log refuses forgery (spec 2.5, 6 and 13.3) -------------------------------------


def _log_home(tmp: Path) -> tuple[ModuleType, Home, str]:
    life = _life()
    if not hasattr(life, "propose"):
        pytest.skip("the lifecycle log is not written yet")
    return life, Home(tmp / "home"), "life-security-store"


def test_propose_refuses_whatever_raises_rank(tmp_path: Path) -> None:
    """An agent may propose outdated, a successor, a conflict, an alias or a tag; never live, a badge,
    a pin, a lens, a shortcut, an expiry or a contraction. A refusal writes nothing."""
    life, home, sid = _log_home(tmp_path)
    for field, value in (
        ("status", "live"),
        ("tier", "truth"),
        ("tier", "verified"),
        ("pin", "csv export"),
        ("lens", "ops"),
        ("decision", "yes"),
        ("expires", "2027-01-01"),
        ("same_as", "Ticket:ATL-2"),
    ):
        with pytest.raises(life.ProposalRefused):
            life.propose(home, sid, "agent-a", "Ticket:ATL-1", field, value)
    with pytest.raises(life.ProposalRefused):
        life.propose(home, sid, "agent-a", "~shortcut:same-project", "shortcut", SAME_PROJECT)
    assert life.history(home, sid) == []


def test_propose_inert(tmp_path: Path) -> None:
    """An agent outdates everything (denial of knowledge): nothing changes. Proposals are not owner facts,
    at most 30 an hour per agent, and (with the resolver) the region's view stays empty."""
    life, home, sid = _log_home(tmp_path)
    log = importlib.import_module("edgewise.lifecycle.log")
    per_hour = log.PROPOSALS_PER_HOUR
    assert per_hour == 30
    targets = sorted(MEMBERS)
    for n in range(per_hour):
        life.propose(home, sid, "agent-a", targets[n % len(targets)], "status", "outdated")
    with pytest.raises(life.ProposalRefused):
        life.propose(home, sid, "agent-a", targets[0], "status", "outdated")
    assert log.read(home, sid).owner_facts == ()
    facts = [e.fact() for e in life.history(home, sid)]
    assert len(facts) == per_hour
    assert {f.source for f in facts} == {"agent"}
    try:
        empty = life.compute(REGION_ID, MEMBERS, facts, life.as_of_instant(AS_OF))
    except NotImplementedError:
        return
    assert empty is life.LifeView.EMPTY


def _tamper(life: ModuleType, home: Home, sid: str, how: str) -> None:
    log = importlib.import_module("edgewise.lifecycle.log")
    path = log.log_path(home, sid)
    records = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    if how == "edit":  # un-outdate in place, digest left as it was
        records[-1]["value"] = "live"
    elif how == "edit-and-rehash":  # the same, with the entry's digest recomputed by a careful forger
        records[-1]["value"] = "live"
        records[-1]["digest"] = log.entry_digest(records[-1])
    else:  # append a well-chained owner entry that badges an item truth, without the owner's key
        forged = {**records[-1], "seq": records[-1]["seq"] + 1, "prev": records[-1]["digest"],
                  "subject": "Ticket:ATL-2", "field": "tier", "value": "truth"}  # fmt: skip
        forged["digest"] = log.entry_digest(forged)
        records.append(forged)
    path.write_text("".join(log.canonical(r) + "\n" for r in records), encoding="utf-8")


@pytest.mark.parametrize("how", ["edit", "edit-and-rehash", "append"])
def test_a_forged_owner_fact_is_refused_by_verify(tmp_path: Path, how: str) -> None:
    """G12: someone with the files (an agent on the machine) edits the log to raise rank. ``verify`` names
    the damage, and every reader fails closed."""
    life, home, sid = _log_home(tmp_path)
    life.mark(home, sid, "Ticket:ATL-1", "status", "outdated")
    assert life.verify(home, sid) == []
    _tamper(life, home, sid, how)
    assert life.verify(home, sid) != []
    log = importlib.import_module("edgewise.lifecycle.log")
    with pytest.raises(life.LifecycleLogError):
        log.read(home, sid)


# History lifts the outdated mask, never the region (G1 with history on) -------------------------------------


def test_history_reaches_members_only(tmp_path: Path) -> None:
    _resolver()
    _walker_reads_life()
    if "history" not in inspect.signature(Edgewise.find).parameters:
        pytest.skip("find takes no history parameter yet")
    path = build_store(tmp_path / "w.rl")
    _plant(
        path,
        "history",
        [
            LifeFact(i, "status", "set", "outdated")
            for i in sorted({*MEMBERS, HIDDEN, "Ticket:BCN-4"} - {"Project:ATL"})
        ],
    )
    scope_path = tmp_path / "atl.toml"
    scope_path.write_text(ATL_SCOPE)
    home = Home(tmp_path / "home")
    grant = grant_for_store(home, path, agent="life", scope_path=scope_path, ttl_seconds=600)
    with Edgewise.open(path, grant=grant, home=home) as ew:
        s = ew.start("life")
        seen: set[str] = set()
        for text in (
            "CSV export never finishes",
            "login fails after password reset",
            "dark mode settings",
            " ".join(VOCAB),
        ):
            result = ew.find(text, k=6, session=s, history=True)
            seen |= {n.id for n in result.nodes}
        assert seen <= MEMBERS
        assert seen & {"Ticket:ATL-1", "Ticket:ATL-2", "Ticket:ATL-5"}, (
            "history did not lift the outdated mask"
        )
