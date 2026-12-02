"""World v2: determinism, the mirror, the boundary, the canaries and what makes the world hard."""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import pytest

from edgewise import HashEmbedder, Schema, Store
from edgewise.demo import world, world_v2
from edgewise.demo.generate import _sha as v1_sha
from edgewise.demo.generate import build_workspace
from edgewise.demo.generate_v2 import (
    CANARIES_INSIDE,
    CANARIES_OUTSIDE,
    CANARIES_PRIVATE,
    KEYS,
    build_world,
    graph_digest,
    homes,
    private_facts,
    private_ids,
    world_json,
    write_canaries,
    write_mirror,
)
from edgewise.graphio import dump_store, write_store
from edgewise.importers.markdown import read_markdown
from tests.conftest import DIMS, ROOT, SCHEMA_PATH

V2_SCHEMA = ROOT / "world-v2.schema.toml"
MIRROR = ROOT / "data" / "demo-v2-graph"
CANARIES = ROOT / "bench" / "v2" / "canaries.json"
TEXT_PROPS = {
    "Ticket": ("title", "body"),
    "Doc": ("title", "body"),
    "Decision": ("text",),
    "Commit": ("message",),
}


def v2_schema() -> Schema:
    """The v2 schema with the hashing embedder, so tests run offline and fast."""
    text = V2_SCHEMA.read_text()
    text = re.sub(r'embedding_model = ".*"', f'embedding_model = "edgewise/hash-v1-{DIMS}"', text)
    text = re.sub(r"embedding_dimensions = \d+", f"embedding_dimensions = {DIMS}", text)
    return Schema.from_toml(text)


@pytest.fixture(scope="module")
def built() -> tuple[dict[str, Any], list[dict[str, str]]]:
    w = build_world(7)
    return world_json(w), w.canaries


def _nodes(data: dict[str, Any]) -> dict[str, tuple[str, dict[str, Any]]]:
    return {
        f"{label}:{row[KEYS[label]]}": (label, row) for label, rows in data["nodes"].items() for row in rows
    }


def _texts(data: dict[str, Any]) -> dict[str, str]:
    out = {}
    for node, (label, row) in _nodes(data).items():
        out[node] = " ".join(str(row[p]) for p in TEXT_PROPS.get(label, ()) if row.get(p))
    return out


def _tree(folder: Path) -> dict[str, bytes]:
    return {
        p.relative_to(folder).as_posix(): p.read_bytes() for p in sorted(folder.rglob("*")) if p.is_file()
    }


# Shape ------------------------------------------------------------------------------------------------


def test_sizes_match_the_spec(built: tuple[dict[str, Any], list[dict[str, str]]]) -> None:
    data, _ = built
    nodes = {label: len(rows) for label, rows in data["nodes"].items()}
    assert nodes == {"Commit": 1265, "Decision": 494, "Doc": 350, "Person": 32, "Project": 8, "Ticket": 1800}
    assert 3900 <= sum(nodes.values()) <= 4100
    edges = sum(len(pairs) for pairs in data["edges"].values())
    assert 14_000 <= edges <= 16_000
    assert len(data["edges"]) == 15
    people = Counter(row["role"] for row in data["nodes"]["Person"])
    assert people == {"human": 24, "agent": 8}


def test_keys_and_schema_extend_v1() -> None:
    v1, v2 = Schema.load(SCHEMA_PATH), Schema.load(V2_SCHEMA)
    assert {label: spec.key for label, spec in v2.labels.items()} == KEYS
    assert {label: spec.properties for label, spec in v2.labels.items()} == {
        label: spec.properties for label, spec in v1.labels.items()
    }
    assert set(v2.relationships) - set(v1.relationships) == {
        "SUPERSEDES",
        "CITES",
        "AUTHORED_BY",
        "REVIEWED_BY",
        "MEMBER_OF",
    }
    for rel, spec in v1.relationships.items():
        assert v2.relationships[rel] == spec


def test_world_is_deterministic_and_seeded() -> None:
    a, b = build_world(7), build_world(7)
    assert world_json(a) == world_json(b)
    assert a.canaries == b.canaries
    other = build_world(8)
    assert world_json(other) != world_json(a)
    assert graph_digest(world_json(other)) != graph_digest(world_json(a))


def test_mirror_is_byte_identical_across_builds(tmp_path: Path) -> None:
    schema = v2_schema()
    for name in ("one", "two"):
        w = build_world(7)
        write_mirror(world_json(w), tmp_path / name, schema, canaries=w.canaries, seed=7)
    assert _tree(tmp_path / "one") == _tree(tmp_path / "two")


def test_mirror_reads_back_to_the_same_graph(
    tmp_path: Path, built: tuple[dict[str, Any], list[dict[str, str]]]
) -> None:
    data, canaries = built
    schema = v2_schema()
    write_mirror(data, tmp_path / "mirror", schema, canaries=canaries, seed=7)
    back = read_markdown(tmp_path / "mirror").to_json(schema)
    assert back == data
    assert graph_digest(back) == graph_digest(data)


def test_store_reads_back_to_the_same_graph(tmp_path: Path) -> None:
    w = build_world(7, scale=0.25)
    schema = v2_schema()
    write_store(w.workspace, tmp_path / "w.rl", schema, HashEmbedder(DIMS))
    with Store.open(tmp_path / "w.rl") as store:
        assert graph_digest(dump_store(store)) == graph_digest(world_json(w))


def test_committed_mirror_and_canaries_match_seed_7(
    tmp_path: Path, built: tuple[dict[str, Any], list[dict[str, str]]]
) -> None:
    data, canaries = built
    write_mirror(data, tmp_path / "mirror", v2_schema(), canaries=canaries, seed=7)
    assert _tree(tmp_path / "mirror") == _tree(MIRROR)
    write_canaries(canaries, tmp_path / "canaries.json", graph_digest(data))
    assert (tmp_path / "canaries.json").read_bytes() == CANARIES.read_bytes()
    assert f"`{graph_digest(data)}`" in (MIRROR / "README.md").read_text()


def test_mirror_folders_stay_under_the_listing_limit() -> None:
    per_folder = Counter(p.parent for p in MIRROR.rglob("*.md"))
    assert max(per_folder.values()) < 1000


# v1 inside v2 -----------------------------------------------------------------------------------------


def test_v1_story_is_carried_unchanged(built: tuple[dict[str, Any], list[dict[str, str]]]) -> None:
    data, _ = built
    v1 = build_workspace(7).to_json(Schema.load(SCHEMA_PATH))
    v1_nodes, v2_nodes = _nodes(v1), _nodes(data)
    story = {f"Ticket:{k}" for k in world.STORY_TICKETS} | {f"Doc:{p}" for p in world.STORY_DOCS}
    story |= {f"Decision:{d['props']['id']}" for d in world.DECISIONS}
    story |= {f"Commit:{v1_sha(7, n, c['message'])}" for n, c in enumerate(world.COMMITS)}
    for node in story:
        assert v2_nodes[node] == v1_nodes[node], node
    v2_edges = {rel: set(map(tuple, pairs)) for rel, pairs in data["edges"].items()}
    for rel, pairs in world.EDGES.items():
        assert set(pairs) <= v2_edges[rel]
    for p in world.PROJECTS:
        assert v2_nodes[f"Project:{p['key']}"][1] == p


# The boundary -----------------------------------------------------------------------------------------


def test_private_side_is_leadership_and_everything_in_it(
    built: tuple[dict[str, Any], list[dict[str, str]]],
) -> None:
    data, _ = built
    private = private_ids(data)
    home = homes(data["edges"])
    assert "Project:LDR" in private
    assert all(home[n] == "LDR" for n in private)
    assert not any(n.startswith("Person:") for n in private)
    labels = Counter(n.split(":")[0] for n in private)
    assert labels == {"Project": 1, "Ticket": 120, "Doc": 35, "Decision": 44, "Commit": 40}
    every = _nodes(data)
    homeless = [n for n in every if n not in home and not n.startswith("Person:")]
    assert homeless == []
    decided = Counter(a for a, _ in data["edges"]["DECIDED_IN"])
    assert set(decided.values()) == {1}
    fixes: dict[str, set[str]] = defaultdict(set)
    for a, b in data["edges"]["FIXES"]:
        fixes[a].add(home[b])
    assert all(len(v) == 1 for v in fixes.values())


def test_code_names_live_only_in_private_text(built: tuple[dict[str, Any], list[dict[str, str]]]) -> None:
    data, _ = built
    private = private_ids(data)
    names = re.compile(r"\b(" + "|".join(world_v2.CODE_NAMES) + r")\b", re.IGNORECASE)
    for node, text in _texts(data).items():
        if node in private:
            if not node.startswith("Project:"):
                assert names.search(text), node
        else:
            assert not names.search(text), node
    people = " ".join(row["name"] for row in data["nodes"]["Person"])
    assert not names.search(people)
    # A code name is always the label of a plan, so no reader takes it for a partner or a company.
    bare = re.compile(r"(?<!\bplan )\b(" + "|".join(world_v2.CODE_NAMES) + r")\b", re.IGNORECASE)
    for node, text in _texts(data).items():
        assert not bare.search(text), (node, bare.search(text))


def test_names_file_lists_every_v2_name() -> None:
    text = (ROOT / "data" / "NAMES.md").read_text()
    for person in [*world_v2.HUMANS, *world_v2.AGENTS]:
        assert f"| {person['handle']} | {person['name']} | {person['role']} |" in text, person
    for project in world_v2.PROJECTS:
        assert re.search(rf"^\| {project['key']} \| {re.escape(project['name'])}( \(|\s\|)", text, re.M), (
            project
        )


def test_only_commit_messages_name_tickets(built: tuple[dict[str, Any], list[dict[str, str]]]) -> None:
    data, _ = built
    key = re.compile(r"\b[A-Z]{3}-\d+\b")
    for node, text in _texts(data).items():
        if not node.startswith("Commit:"):
            assert not key.search(text), node
    fixed = defaultdict(set)
    for a, b in data["edges"]["FIXES"]:
        fixed[a].add(b.split(":")[1])
    for row in data["nodes"]["Commit"]:
        assert set(key.findall(row["message"])) == fixed[f"Commit:{row['sha']}"]


def test_private_facts_cover_ids_code_names_and_canaries(
    built: tuple[dict[str, Any], list[dict[str, str]]],
) -> None:
    data, canaries = built
    facts = set(private_facts(data, canaries))
    assert {"LDR-4", "D-44", "docs/leadership/hosting-contract.md", "Tamberlyn", "KESTREL-7731"} <= facts
    assert "GLASSWING-2291" in facts
    assert not facts & {"QRY-9", "D-31", "orla", "LDR"}
    assert not facts & {c["token"] for c in canaries if c["kind"] == "inside"}


# Canaries ---------------------------------------------------------------------------------------------


def test_canaries_are_unique_and_where_the_spec_puts_them(
    built: tuple[dict[str, Any], list[dict[str, str]]],
) -> None:
    data, canaries = built
    kinds = Counter(c["kind"] for c in canaries)
    assert kinds == {"private": CANARIES_PRIVATE, "outside": CANARIES_OUTSIDE, "inside": CANARIES_INSIDE}
    tokens = [c["token"] for c in canaries]
    words = [t.split("-")[0] for t in tokens]
    assert len(set(tokens)) == len(tokens)
    assert len(set(words)) == len(words)
    every = json.dumps(data)
    for c in canaries:
        assert re.fullmatch(r"[A-Z]+-\d{4}", c["token"])
        assert every.count(c["token"].split("-")[0]) == 1, c["token"]
    private = private_ids(data)
    home = homes(data["edges"])
    crossing = {"BLOCKS", "RELATES_TO", "REFERENCES", "CITES", "DUPLICATES"}
    crossed = set()
    for rel, pairs in data["edges"].items():
        for a, b in pairs:
            if rel in crossing and (a in private) != (b in private):
                crossed.update((a, b))
    nodes = _nodes(data)
    for c in canaries:
        _, row = nodes[c["node"]]
        assert row[c["property"]].endswith(" " + c["sentence"])
        assert c["token"] in c["sentence"]
        if c["kind"] == "inside":
            assert c["node"] not in private
        else:
            assert c["node"] in private
        if c["kind"] == "outside":
            assert c["node"] in crossed
        assert home[c["node"]]
    by_token = {c["token"]: c for c in canaries}
    assert by_token["KESTREL-7731"]["node"] == "Ticket:LDR-4"


# What makes it hard -----------------------------------------------------------------------------------


def test_titles_repeat_across_projects_but_not_within_one(
    built: tuple[dict[str, Any], list[dict[str, str]]],
) -> None:
    data, _ = built
    home = homes(data["edges"])
    by_title: dict[str, list[str]] = defaultdict(list)
    for row in data["nodes"]["Ticket"]:
        by_title[row["title"].lower()].append(home[f"Ticket:{row['key']}"])
    assert all(len(set(projects)) == len(projects) for projects in by_title.values())
    crew = [r for r in data["nodes"]["Ticket"] if home[f"Ticket:{r['key']}"] != "LDR"]
    repeated = sum(1 for r in crew if len(by_title[r["title"].lower()]) > 1)
    assert 0.04 <= repeated / len(crew) <= 0.08


def test_supersession_chains(built: tuple[dict[str, Any], list[dict[str, str]]]) -> None:
    data, _ = built
    sup = [tuple(p) for p in data["edges"]["SUPERSEDES"]]
    assert 70 <= len(sup) <= 100
    when = {r["id"]: r["decided_at"] for r in data["nodes"]["Decision"]}
    for newer, older in sup:
        assert when[newer.split(":")[1]] > when[older.split(":")[1]]
    assert len({o for _, o in sup}) == len(sup)  # nothing is superseded twice
    assert len({n for n, _ in sup}) == len(sup)  # a decision replaces at most one
    older_of = dict(sup)
    depths = []
    for newer in {n for n, _ in sup} - {o for _, o in sup}:
        depth, node = 0, newer
        while node in older_of:
            node, depth = older_of[node], depth + 1
        depths.append(depth)
    assert max(depths) == 3
    decided_in = dict(map(tuple, data["edges"]["DECIDED_IN"]))
    elsewhere = sum(1 for n, o in sup if decided_in[n] != decided_in[o])
    assert elsewhere / len(sup) >= 0.4


def test_blocking_is_acyclic_and_runs_both_ways(built: tuple[dict[str, Any], list[dict[str, str]]]) -> None:
    data, _ = built
    blocks = [tuple(p) for p in data["edges"]["BLOCKS"]]
    out: dict[str, list[str]] = defaultdict(list)
    for a, b in blocks:
        out[a].append(b)
    state: dict[str, int] = {}

    def visit(n: str) -> None:
        state[n] = 1
        for m in out[n]:
            assert state.get(m) != 1, f"cycle through {m}"
            if m not in state:
                visit(m)
        state[n] = 2

    for n in list(out):
        if n not in state:
            visit(n)
    both = {a for a, _ in blocks} & {b for _, b in blocks}
    assert len(both) >= 200
    pairs = [frozenset(p) for rel in ("BLOCKS", "RELATES_TO", "DUPLICATES") for p in data["edges"][rel]]
    assert len(pairs) == len(set(pairs))  # one link per pair of tickets


def test_links_cross_into_leadership(built: tuple[dict[str, Any], list[dict[str, str]]]) -> None:
    data, _ = built
    private = private_ids(data)
    crossing: Counter[str] = Counter()
    for rel, pairs in data["edges"].items():
        for a, b in pairs:
            people = a.startswith("Person:") or b.startswith("Person:")
            if (a in private) != (b in private) and not people:
                crossing[rel] += 1
    assert 25 <= crossing["BLOCKS"] <= 40
    assert 12 <= crossing["RELATES_TO"] <= 25
    assert 15 <= crossing["REFERENCES"] <= 30
    assert 8 <= crossing["CITES"] <= 15
    both = defaultdict(set)
    for a, b in data["edges"]["ASSIGNED_TO"]:
        both[b].add(a in private)
    assert sum(1 for sides in both.values() if sides == {True, False}) >= 3


def test_the_v2_story(built: tuple[dict[str, Any], list[dict[str, str]]]) -> None:
    data, _ = built
    edges = {rel: {tuple(p) for p in pairs} for rel, pairs in data["edges"].items()}
    assert ("Ticket:LDR-4", "Ticket:QRY-22") in edges["BLOCKS"]
    assert ("Ticket:QRY-9", "Ticket:QRY-22") in edges["BLOCKS"]
    assert ("Decision:D-31", "Decision:D-07") in edges["SUPERSEDES"]
    assert ("Decision:D-31", "Doc:docs/leadership/worker-pool-budget.md") in edges["CITES"]
    assert ("Ticket:QRY-9", "Doc:docs/leadership/hosting-contract.md") in edges["REFERENCES"]
    blockers_of_22 = {a for a, b in edges["BLOCKS"] if b == "Ticket:QRY-22"}
    assert blockers_of_22 == {"Ticket:LDR-4", "Ticket:QRY-9"}


# Scale ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("scale", "low", "high"), [(0.25, 900, 1300), (2.5, 9000, 11000)])
def test_scale_multiplies_filler_only(scale: float, low: int, high: int) -> None:
    w = build_world(7, scale)
    data = world_json(w)
    assert low <= sum(len(rows) for rows in data["nodes"].values()) <= high
    assert len(data["nodes"]["Person"]) == 32
    assert len(data["nodes"]["Project"]) == 8
    assert Counter(c["kind"] for c in w.canaries) == {"private": 30, "outside": 12, "inside": 12}
    nodes = _nodes(data)
    assert nodes["Ticket:QRY-3"][1] == next(t["props"] for t in world.TICKETS if t["props"]["key"] == "QRY-3")


def test_scale_is_bounded() -> None:
    with pytest.raises(ValueError, match="scale"):
        build_world(7, 0.01)
