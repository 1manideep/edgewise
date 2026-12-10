"""One-call briefs and the hub-aware engine under them (``brief.py``, ``connect.py``).

The leak test asks the same questions two ways: (a) the crew region on the whole world v2 store, and
(b) a store where everything outside that region is physically deleted, under a scope that hides
nothing. Every brief and every engine answer must be byte-identical. A deliberately broken build,
which counts a node's links in the whole store instead of the region, must fail the same comparison,
so the test is shown able to fail.
"""

from __future__ import annotations

import json
import random
from collections.abc import Iterator
from pathlib import Path

import pytest

from edgewise import connect, prebrief
from edgewise.bench.arm_attached import BRIEF_HEAD, G_READS, READ_HEAD, SEARCH_HEAD, PreBriefedArm, attach
from edgewise.bench.arm_edgewise_v2 import CREW_SCOPE, protocol
from edgewise.bench.arms import edgewise_tool_specs
from edgewise.bench.arms_v2 import ArmSetup, make_v2_arm
from edgewise.bench.providers import ScriptedProvider
from edgewise.bench.runner_v2 import run_conversation
from edgewise.bench.v2 import BASE_PROMPT, WorldIndex, load_questions
from edgewise.brief import Briefer
from edgewise.connect import Params, RegionGraph
from edgewise.grants import Gate, Home, grant_for_store, load_agent
from edgewise.mcp_server import BRIEF_INSTRUCTIONS, INSTRUCTIONS, instructions_for
from edgewise.render import render
from edgewise.walker import Edgewise, EdgewiseError
from tests.conftest import DIMS, v2_schema

ROOT = Path(__file__).resolve().parents[1]
CREW = ROOT / CREW_SCOPE
DEV = ROOT / "bench" / "v2" / "questions-dev.toml"
CREW_PROJECTS = ("HLP", "IDN", "LNT", "OPS", "QRY", "SRH", "TLY")


# The engine on a small hand-made graph -------------------------------------------------------------------


def _graph(links: list[tuple[str, str, str]], p: Params | None = None, both: bool = True) -> RegionGraph:
    ids = sorted({a for a, _, _ in links} | {b for _, _, b in links})
    return RegionGraph.build(
        ids,
        lambda i: i.partition(":")[0],
        links,
        lambda rel, d, here, there: both or d == "out",
        p,
    )


def _text(g: RegionGraph, c: connect.Chain) -> list[str]:
    return [g.ids[n] for n in c.nodes]


def test_a_hub_is_a_door_not_a_hallway() -> None:
    # Ticket:A and Ticket:B share a busy project (70 tickets) and are joined by a real chain via C.
    links = [(f"Ticket:T{i}", "IN_PROJECT", "Project:P") for i in range(70)]
    links += [("Ticket:A", "IN_PROJECT", "Project:P"), ("Ticket:B", "IN_PROJECT", "Project:P")]
    links += [("Ticket:A", "BLOCKS", "Ticket:C"), ("Ticket:C", "BLOCKS", "Ticket:B")]
    g = _graph(links)
    assert g.hub[g.index["Project:P"]]
    c = connect.connect(g, g.index["Ticket:A"], g.index["Ticket:B"])
    assert c.status == "linked"
    assert _text(g, c) == ["Ticket:A", "Ticket:C", "Ticket:B"]
    # Without the chain, the only route is through the hub: no meaningful link, and the hub is named.
    g2 = _graph([x for x in links if x[1] != "BLOCKS"] + [("Ticket:C", "BLOCKS", "Ticket:T1")])
    c2 = connect.connect(g2, g2.index["Ticket:A"], g2.index["Ticket:B"])
    assert c2.status == "none"
    assert c2.shared_hub == g2.index["Project:P"]


def test_type_filter_and_direction() -> None:
    links = [
        ("Ticket:A", "BLOCKS", "Ticket:B"),
        ("Ticket:B", "BLOCKS", "Ticket:C"),
        ("Ticket:A", "DUPLICATES", "Ticket:C"),
        ("Ticket:D", "BLOCKS", "Ticket:C"),
        ("Ticket:A", "BLOCKS", "Ticket:D"),
    ]
    g = _graph(links)
    a, c = g.index["Ticket:A"], g.index["Ticket:C"]
    assert _text(g, connect.connect(g, a, c)) == ["Ticket:A", "Ticket:C"]  # one strong direct link beats two
    only = frozenset({"BLOCKS"})
    typed = connect.connect(g, a, c, types=only, way="out", bounded=False)
    assert _text(g, typed) == ["Ticket:A", "Ticket:B", "Ticket:C"]  # ties break by node order
    assert all(not e.back and e.type == "BLOCKS" for e in typed.steps)
    assert connect.connect(g, c, a, types=only, way="out", bounded=False).status == "none"
    assert connect.connect(g, c, a, types=only, way="in", bounded=False).status != "none"


def test_three_anchors_meet_at_one_node() -> None:
    links = [
        ("Decision:D1", "DECIDED_IN", "Ticket:T"),
        ("Commit:c1", "FIXES", "Ticket:T"),
        ("Doc:d1", "REFERENCES", "Doc:d2"),
        ("Ticket:T", "REFERENCES", "Doc:d1"),
    ]
    g = _graph(links)
    chains = connect.join(g, [g.index["Decision:D1"], g.index["Commit:c1"], g.index["Doc:d2"]])
    assert chains is not None
    assert {g.ids[c.nodes[-1]] for c in chains} == {"Ticket:T"}


def test_typed_paths_keep_direction_and_use_counts() -> None:
    links = [
        ("Ticket:B1", "BLOCKS", "Ticket:X"),
        ("Ticket:B2", "BLOCKS", "Ticket:B1"),
        ("Ticket:X", "BLOCKS", "Ticket:Y"),
        ("Ticket:B2", "ASSIGNED_TO", "Person:p"),
        ("Ticket:Y", "ASSIGNED_TO", "Person:q"),
    ]
    g = _graph(links)
    x = g.index["Ticket:X"]
    paths = connect.typed_paths(
        g, x, frozenset({"BLOCKS", "ASSIGNED_TO"}), 3, uses={"BLOCKS": 2, "ASSIGNED_TO": 1}
    )
    ends = {tuple(g.ids[n] for n in nodes) for nodes, _ in paths}
    assert ("Ticket:X", "Ticket:B1", "Ticket:B2", "Person:p") in ends
    # A second BLOCKS step never turns around: X <-BLOCKS- B1 then -BLOCKS-> elsewhere is not walked.
    for _nodes, steps in paths:
        blocks = [s.back for s in steps if s.type == "BLOCKS"]
        assert len(set(blocks)) <= 1


# The brief on world v2 -----------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def deleted_store(v2_store_path: Path, tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path]:
    """World v2 with every node outside the crew region and every link touching one physically
    deleted, and a scope over it that hides nothing (the region starts at the seven crew projects)."""
    from edgewise.demo.generate_v2 import build_world
    from edgewise.embed import HashEmbedder
    from edgewise.graphio import Workspace, write_store

    home = Home(tmp_path_factory.mktemp("crew-home"))
    grant = grant_for_store(home, v2_store_path, agent="leak", scope_path=CREW, ttl_seconds=3600)
    with Edgewise.open(v2_store_path, grant=grant, home=home) as ew:
        members = set(ew.members)
    ws = build_world(7).workspace
    keys = {label: spec.key for label, spec in v2_schema().labels.items()}
    kept = Workspace(
        nodes={
            label: [r for r in rows if f"{label}:{r[keys[label]]}" in members]
            for label, rows in ws.nodes.items()
        },
        edges={
            rel: [(a, b) for a, b in pairs if a in members and b in members]
            for rel, pairs in ws.edges.items()
        },
    )
    root = tmp_path_factory.mktemp("deleted")
    path = root / "crew-only.rl"
    write_store(kept, path, v2_schema(), HashEmbedder(DIMS))
    crew_text = CREW.read_text()
    scope_text = crew_text[: crew_text.index("[region.exclude]")].replace(
        'id = "v2-crew"', 'id = "v2-crew-only"'
    )
    scope_text += "\n[limits]\n" + crew_text.split("[limits]", 1)[1]
    scope = root / "scope-crew-only.toml"
    scope.write_text(scope_text)
    return path, scope


def _walker(store: Path, scope: Path, home: Path) -> Edgewise:
    h = Home(home)
    grant = grant_for_store(h, store, agent="leak", scope_path=scope, ttl_seconds=3600, brief=True)
    return Edgewise.open(store, grant=grant, home=h)


@pytest.fixture
def both_worlds(
    v2_store_path: Path, deleted_store: tuple[Path, Path], tmp_path: Path
) -> Iterator[tuple[Edgewise, Edgewise]]:
    region = _walker(v2_store_path, CREW, tmp_path / "a")
    deleted = _walker(deleted_store[0], deleted_store[1], tmp_path / "b")
    try:
        yield region, deleted
    finally:
        region.close()
        deleted.close()


def _questions(ew: Edgewise) -> list[str]:
    """Every dev question, and seeded pair and triple questions over random crew tickets, which reach
    the two- and three-anchor shapes and the busy-node tolls."""
    _, dev = load_questions(DEV)
    rng = random.Random(11)
    tickets = sorted(i for i in ew.members if i.startswith("Ticket:"))
    out = [q.question for q in dev]
    for _ in range(25):
        a, b = rng.sample(tickets, 2)
        out.append(f"How is {a.partition(':')[2]} connected to {b.partition(':')[2]}?")
    for _ in range(5):
        a, b, c = rng.sample(tickets, 3)
        out.append(f"What joins {a.partition(':')[2]}, {b.partition(':')[2]} and {c.partition(':')[2]}?")
    return out


def _engine(ew: Edgewise, pairs: int = 300) -> list[tuple[str, int, list[str]]]:
    g = ew.briefer.graph
    rng = random.Random(5)
    out = []
    for _ in range(pairs):
        a, b = rng.sample(g.ids, 2)
        c = connect.connect(g, g.index[a], g.index[b])
        out.append((c.status, c.cost, [g.ids[n] for n in c.nodes]))
    return out


def _briefs(ew: Edgewise, questions: list[str]) -> list[str]:
    return [render(ew.brief(q, client=f"q{i}")) for i, q in enumerate(questions)]


def _break(ew: Edgewise) -> None:
    """The broken build: busy-ness counted over every stored link, hidden ones too."""
    rows = ew.store.run(
        "MATCH (a)-[r]->(b) WHERE a._id IS NOT NULL AND b._id IS NOT NULL "
        "RETURN a._id AS a, type(r) AS t, b._id AS b"
    )
    every = [(str(r["a"]), str(r["t"]), str(r["b"])) for r in rows]
    good = ew.briefer
    ew._briefer = Briefer(
        graph=RegionGraph.build(
            sorted(ew.members),
            ew._label,
            ew.region_links(),
            ew._walkable,
            degree_of=connect.degree_counts(every),
        ),
        lex=good.lex,
        schema_types=good.schema_types,
        allowed_types=good.allowed_types,
        labels=good.labels,
        ends=good.ends,
    )


def test_brief_is_identical_on_the_deleted_world(both_worlds: tuple[Edgewise, Edgewise]) -> None:
    region, deleted = both_worlds
    assert region.members == deleted.members
    assert region.briefer.graph.ids == deleted.briefer.graph.ids
    assert region.briefer.graph.degree == deleted.briefer.graph.degree
    questions = _questions(region)
    assert _briefs(region, questions) == _briefs(deleted, questions)
    assert _engine(region) == _engine(deleted)


def test_the_leak_test_catches_a_broken_build(both_worlds: tuple[Edgewise, Edgewise]) -> None:
    region, deleted = both_worlds
    _break(region)
    questions = _questions(region)
    differ = sum(x != y for x, y in zip(_engine(region), _engine(deleted), strict=True))
    differ += sum(
        x != y for x, y in zip(_briefs(region, questions), _briefs(deleted, questions), strict=True)
    )
    assert differ > 0


def test_brief_names_no_private_item(v2_store_path: Path, world: WorldIndex, tmp_path: Path) -> None:
    ew = _walker(v2_store_path, CREW, tmp_path)
    try:
        for i, q in enumerate(_questions(ew)):
            r = ew.brief(q, client=f"q{i}")
            assert not {n.id for n in r.nodes} & world.private
            assert not any(f"{k}-" in r.text for k in ("LDR",))
    finally:
        ew.close()


def test_brief_feeds_answer_and_keeps_receipts(v2_store_path: Path, tmp_path: Path) -> None:
    ew = _walker(v2_store_path, CREW, tmp_path)
    try:
        r = ew.brief("Which person is QRY-64 assigned to?", keys=["QRY-64"], client="c")
        assert r.text.startswith(
            "QRY-64 (Ticket: Download link shows the wrong totals · in progress) -ASSIGNED_TO-> "
        )
        assert "Ticket:QRY-64" in {n.id for n in r.nodes}
        cited = [n.id.partition(":")[2] for n in r.nodes]
        done = ew.answer("It is assigned.", cited, client="c")
        assert set(done.cites) == {n.id for n in r.nodes}
        with pytest.raises(EdgewiseError, match="brief needs a question"):
            ew.brief(" ", client="d")
        # A type the region does not have no longer refuses the call (``brief_args``): the brief is the
        # question's own, and its last line says what was left out.
        typo = ew.brief("Which tickets block QRY-49?", types=["NOT_A_TYPE"], client="e")
        plain = ew.brief("Which tickets block QRY-49?", client="f")
        assert typo.text.startswith(plain.text + "\n")
        assert typo.text.splitlines()[-1].startswith('Left out types "NOT_A_TYPE": no such link type or kind')
    finally:
        ew.close()


# The brief profile -----------------------------------------------------------------------------------------


def test_the_brief_profile_publishes_two_tools() -> None:
    tools = edgewise_tool_specs("brief")
    assert [t.name for t in tools] == ["brief", "answer"]
    assert protocol(tools) == "brief"
    assert protocol(edgewise_tool_specs()) == "v2"
    assert [t.name for t in edgewise_tool_specs()] == ["find", "walk", "path", "answer", "why"]
    assert instructions_for("brief") == BRIEF_INSTRUCTIONS
    assert instructions_for() == INSTRUCTIONS
    # Small enough to ride along on every turn: well under the full profile.
    size = len(BRIEF_INSTRUCTIONS) + sum(len(t.description) + len(str(t.input_schema)) for t in tools)
    full = len(INSTRUCTIONS) + sum(
        len(t.description) + len(str(t.input_schema)) for t in edgewise_tool_specs()
    )
    assert size < full / 2


def test_brief_is_opt_in_on_a_grant(v2_store_path: Path, tmp_path: Path) -> None:
    home = Home(tmp_path / "home")
    plain = grant_for_store(home, v2_store_path, agent="plain", scope_path=CREW, ttl_seconds=3600)
    assert plain.tools == ("find", "walk", "path", "answer", "why")
    gate = Gate(home, plain, load_agent(home, "plain"), plain.store_id)
    assert gate.authorize("brief", {"question": "x"}).reason_code == "CAVEAT_NOT_SATISFIED"
    briefed = grant_for_store(
        home, v2_store_path, agent="briefed", scope_path=CREW, ttl_seconds=3600, brief=True
    )
    assert briefed.tools == ("find", "walk", "path", "answer", "why", "brief")
    gate = Gate(home, briefed, load_agent(home, "briefed"), briefed.store_id)
    assert gate.authorize("brief", {"question": "x"}).allowed


# Arms P and G: the context attached to the question ---------------------------------------------------


def test_the_attached_brief_is_identical_on_the_deleted_world(
    both_worlds: tuple[Edgewise, Edgewise], v2_store_path: Path, deleted_store: tuple[Path, Path]
) -> None:
    """Arm P's whole first message, built through the MCP server and the bench adapter as the runner
    builds it, is the same byte for byte on the crew region and on a store where everything outside it
    is deleted; so are the items it hands over."""
    questions = _questions(both_worlds[0])
    arms = [PreBriefedArm(v2_store_path, CREW), PreBriefedArm(deleted_store[0], deleted_store[1])]
    try:
        made = [[arm.prepare(q) for q in questions] for arm in arms]
    finally:
        for arm in arms:
            arm.close()
    for (prompt_a, calls_a), (prompt_b, calls_b) in zip(*made, strict=True):
        assert [c.name for c in calls_a] == ["brief"]
        assert not calls_a[0].outcome.is_error, calls_a[0].outcome.text
        assert prompt_a == prompt_b
        assert calls_a[0].outcome.nodes == calls_b[0].outcome.nodes
    assert all(BRIEF_HEAD in p and len(p.split(BRIEF_HEAD, 1)[1].strip()) > 0 for p, _ in made[0])


def test_arm_p_answers_in_one_turn_with_no_tools(v2_store_path: Path) -> None:
    _, dev = load_questions(DEV)
    q = next(x for x in dev if x.id == "d24")
    seen: dict[str, object] = {}

    def plan_for(question: str, tools: object) -> object:
        seen["prompt"], seen["tools"] = question, list(tools)  # type: ignore[call-overload]
        return lambda _q, _history: "Nothing blocks IDN-127 (IDN-127)."

    arm = make_v2_arm("P", ArmSetup(store=v2_store_path))
    try:
        assert arm.tools == []
        assert arm.system == BASE_PROMPT
        events = run_conversation(arm, ScriptedProvider(plan_for), q, run=1)  # type: ignore[arg-type]
    finally:
        arm.close()
    assert seen["tools"] == []
    assert str(seen["prompt"]).startswith(q.question + "\n\n" + BRIEF_HEAD + "\n")
    pre = [e for e in events if e["event"] == "tool"]
    assert [(e["name"], e["turn"], e["pre"]) for e in pre] == [("brief", 0, True)]
    assert "IDN-127" in pre[0]["result"]
    attached = next(e for e in events if e["event"] == "attached")
    assert attached["text"] == seen["prompt"]
    final = events[-1]
    assert (final["text"], final["turns"], final["error"]) == ("Nothing blocks IDN-127 (IDN-127).", 1, None)


def test_arm_g_attaches_a_search_and_the_top_reads(v2_store_path: Path) -> None:
    _, dev = load_questions(DEV)
    arm = make_v2_arm("G", ArmSetup(store=v2_store_path))
    try:
        assert arm.tools == []
        assert arm.system == BASE_PROMPT
        prompt, calls = arm.prepare(dev[0].question)
    finally:
        arm.close()
    assert [c.name for c in calls] == ["search"] + ["read_item"] * G_READS
    top = [r["id"] for r in json.loads(calls[0].outcome.text)["results"]][:G_READS]
    assert [c.input["id"] for c in calls[1:]] == top
    assert prompt == attach(
        dev[0].question,
        [
            SEARCH_HEAD + "\n" + calls[0].outcome.text,
            READ_HEAD.format(n=G_READS) + "\n" + "\n".join(c.outcome.text for c in calls[1:]),
        ],
    )


def test_the_hook_adds_the_brief_only_when_the_prompt_names_an_item(
    v2_store_path: Path, tmp_path: Path
) -> None:
    ew = _walker(v2_store_path, CREW, tmp_path)
    try:
        out = prebrief.hook_output(
            ew, {"hook_event_name": "UserPromptSubmit", "prompt": "Which tickets block IDN-127?"}
        )
        assert out is not None
        context = json.loads(out)["hookSpecificOutput"]
        assert context["hookEventName"] == "UserPromptSubmit"
        assert context["additionalContext"].startswith(
            prebrief.HEAD + "\nNothing -BLOCKS-> IDN-127 (Ticket: "
        )
        assert prebrief.hook_output(ew, {"prompt": "refactor the parser to use a dict"}) is None
        assert prebrief.hook_output(ew, {"prompt": ""}) is None
        assert prebrief.hook_output(ew, {}) is None
    finally:
        ew.close()
