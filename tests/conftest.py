"""A small made-up workspace for tests. Every name and fact here is invented."""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from edgewise import (
    Edgewise,
    FastEmbedder,
    HashEmbedder,
    Home,
    Schema,
    Store,
    compile_scope,
    grant_for_store,
    region,
)
from edgewise.scope import CompiledScope, Scope

if TYPE_CHECKING:
    from edgewise.bench.v2 import WorldIndex

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATH = ROOT / "edgewise.schema.toml"
SCOPES = ROOT / "scopes"
DIMS = 64
# The scopes in scopes/ written for this schema (the pawl-* ones are for pawl.schema.toml).
STORE_SCOPES = ("no-people", "open", "project-only")


def test_schema() -> Schema:
    """The default schema with the hashing embedder, so tests run offline and fast."""
    text = SCHEMA_PATH.read_text()
    text = re.sub(r'embedding_model = ".*"', f'embedding_model = "edgewise/hash-v1-{DIMS}"', text)
    text = re.sub(r"embedding_dimensions = \d+", f"embedding_dimensions = {DIMS}", text)
    return Schema.from_toml(text)


test_schema.__test__ = False  # type: ignore[attr-defined]

NODES: dict[str, list[dict[str, Any]]] = {
    "Project": [
        {"key": "ATL", "name": "Atlas", "summary": "Data export and reporting service."},
        {"key": "BCN", "name": "Beacon", "summary": "The mobile app and its login flow."},
    ],
    "Person": [
        {"handle": "ana", "name": "Ana Lindqvist", "role": "human"},
        {"handle": "kofi", "name": "Kofi Brandt", "role": "human"},
        {"handle": "lint-bot", "name": "Lint Bot", "role": "agent"},
    ],
    "Ticket": [
        {
            "key": "ATL-1",
            "title": "Export to CSV times out",
            "body": "Large exports stop after sixty seconds.",
            "status": "open",
            "priority": "high",
            "created": "2026-11-02T09:00:00Z",
            "updated": "2026-11-20T10:00:00Z",
        },
        {
            "key": "ATL-2",
            "title": "Move the export worker to a queue",
            "body": "Run exports on the job queue so they can take longer.",
            "status": "in progress",
            "priority": "high",
            "created": "2026-11-05T09:00:00Z",
        },
        {
            "key": "BCN-3",
            "title": "Login fails after password reset",
            "body": "Users with a fresh reset token see an error page.",
            "status": "open",
            "priority": "medium",
        },
        {
            "key": "BCN-4",
            "title": "Add dark mode to settings",
            "body": "The codename for this work is falcon. Keep it quiet.",
            "status": "done",
            "priority": "low",
        },
        {
            "key": "ATL-5",
            "title": "CSV export never finishes",
            "body": "Same as the timeout report.",
            "status": "closed",
            "priority": "medium",
        },
    ],
    "Decision": [
        {
            "id": "D-1",
            "text": "Exports run on the job queue from now on.",
            "decided_at": "2026-11-10T15:00:00Z",
        },
    ],
    "Doc": [
        {
            "path": "docs/export.md",
            "title": "Export design",
            "body": "How the export worker streams rows to CSV.",
        },
    ],
    "Commit": [
        {
            "sha": "a1b2c3d",
            "message": "Raise the export timeout to five minutes",
            "at": "2026-11-21T08:00:00Z",
        },
    ],
}

EDGES: dict[str, list[tuple[str, str]]] = {
    "IN_PROJECT": [
        ("Ticket:ATL-1", "Project:ATL"),
        ("Ticket:ATL-2", "Project:ATL"),
        ("Ticket:ATL-5", "Project:ATL"),
        ("Ticket:BCN-3", "Project:BCN"),
        ("Ticket:BCN-4", "Project:BCN"),
        ("Doc:docs/export.md", "Project:ATL"),
    ],
    "ASSIGNED_TO": [("Ticket:ATL-1", "Person:ana"), ("Ticket:BCN-3", "Person:kofi")],
    "REPORTED_BY": [("Ticket:ATL-1", "Person:kofi"), ("Ticket:BCN-4", "Person:lint-bot")],
    "BLOCKS": [("Ticket:ATL-2", "Ticket:ATL-1")],
    "DUPLICATES": [("Ticket:ATL-5", "Ticket:ATL-1")],
    "DECIDED_IN": [("Decision:D-1", "Ticket:ATL-2")],
    "DECIDED_BY": [("Decision:D-1", "Person:ana")],
    "REFERENCES": [("Ticket:ATL-1", "Doc:docs/export.md")],
    "FIXES": [("Commit:a1b2c3d", "Ticket:ATL-1")],
}


def build_store(
    path: Path,
    *,
    changes: Mapping[str, Mapping[str, Any]] | None = None,
    store_id: str = "test-store",
    real_model: bool = False,
) -> Path:
    """Build the workspace at ``path``, with the region of every scope in ``STORE_SCOPES``. ``changes``
    maps a node id to property overrides.

    ``real_model`` uses the default schema and the local embedding model instead of hashing.
    """
    schema = Schema.load(SCHEMA_PATH) if real_model else test_schema()
    changes = changes or {}
    embedder = FastEmbedder() if real_model else HashEmbedder(DIMS)
    store = Store.create(path, schema, embedder, store_id=store_id)
    with store:
        for label, rows in NODES.items():
            key = schema.label(label).key
            out = []
            for row in rows:
                node_id = f"{label}:{row[key]}"
                out.append({**row, **changes.get(node_id, {})})
            store.add_nodes(label, out)
        for rel, pairs in EDGES.items():
            store.add_edges(rel, pairs)
        for name in STORE_SCOPES:
            compiled = compile_scope(Scope.load(SCOPES / f"{name}.toml"), schema)
            region.write(store, compiled, region.compute(store, compiled))
    return path


def scope(name: str, schema: Schema | None = None) -> CompiledScope:
    return compile_scope(Scope.load(SCOPES / f"{name}.toml"), schema or test_schema())


def grant_file(home: Home, agent: str, scope_id: str) -> Path:
    """The one grant file ``home`` holds for ``agent`` and ``scope_id``, whichever store it is on (the
    store's id ends the file name). Fails if there is none or more than one."""
    found = sorted((home.root / "grants").glob(f"{agent}.{scope_id}.*.token"))
    assert len(found) == 1, f"{agent}.{scope_id}: {[p.name for p in found]}"
    return found[0]


def walker(store_path: Path, scope_name: str, home: Home, *, agent: str = "tester") -> Edgewise:
    """An Edgewise on ``store_path`` under a fresh grant for ``scopes/<scope_name>.toml``."""
    grant = grant_for_store(
        home, store_path, agent=agent, scope_path=SCOPES / f"{scope_name}.toml", ttl_seconds=3600
    )
    return Edgewise.open(store_path, grant=grant, home=home)


@pytest.fixture(scope="session")
def store_path(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_store(tmp_path_factory.mktemp("store") / "work.rl")


V2_SCHEMA = ROOT / "world-v2.schema.toml"


def v2_schema() -> Schema:
    """The world v2 schema with the hashing embedder, so tests run offline and fast."""
    text = V2_SCHEMA.read_text()
    text = re.sub(r'embedding_model = ".*"', f'embedding_model = "edgewise/hash-v1-{DIMS}"', text)
    text = re.sub(r"embedding_dimensions = \d+", f"embedding_dimensions = {DIMS}", text)
    return Schema.from_toml(text)


@pytest.fixture(scope="session")
def v2_built(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """World v2 at seed 7 and scale 1, the bench's world, with hashed vectors, built once per session.
    Every Cypher answer is the same as on the real store: only the vectors differ, and no question reads
    them. Tests never open it: they get a copy (``v2_store_path``)."""
    from edgewise.demo.generate_v2 import build_world
    from edgewise.graphio import write_store

    path = tmp_path_factory.mktemp("v2-built") / "demo-v2.rl"
    write_store(build_world(7).workspace, path, v2_schema(), HashEmbedder(DIMS))
    return path


@pytest.fixture(scope="module")
def v2_store_path(v2_built: Path, tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    """A copy of world v2 for one test module. Issuing a grant writes its region into the store, so a
    module that issues grants never changes the store another module sees: every module starts from
    the world as built, whatever ran before it."""
    import shutil

    folder = tmp_path_factory.mktemp("v2")
    path = folder / "demo-v2.rl"
    shutil.copyfile(v2_built, path)
    yield path
    shutil.rmtree(folder, ignore_errors=True)


@pytest.fixture(scope="session")
def world() -> WorldIndex:
    """What the bench v2 scorer knows about world v2 at seed 7."""
    from edgewise.bench.v2 import WorldIndex

    return WorldIndex.build()


@pytest.fixture(scope="session")
def doctored_store_path(v2_built: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A copy of the world v2 store whose crew region was written with one private node in it,
    Ticket:LDR-13, as an engine bug would write it: the digest and the count on the region node match
    its links, so only the bench's own crew set can catch it."""
    import shutil

    from edgewise import region
    from edgewise.bench.arm_edgewise_v2 import CREW_SCOPE
    from edgewise.scope import Scope, compile_scope
    from edgewise.store import Store

    path = tmp_path_factory.mktemp("doctored") / "demo-v2.rl"
    shutil.copyfile(v2_built, path)
    with Store.open(path, read_only=False) as store:
        scope = compile_scope(Scope.load(ROOT / CREW_SCOPE), store.schema)
        found = region.compute(store, scope)
        assert "Ticket:LDR-13" not in found
        region.write(store, scope, {**found, "Ticket:LDR-13": 3})
    return path


@pytest.fixture
def home(tmp_path: Path) -> Home:
    return Home(tmp_path / "home")


@pytest.fixture
def open_ew(store_path: Path, home: Home) -> Iterator[Edgewise]:
    with walker(store_path, "open", home) as ew:
        yield ew


@pytest.fixture
def no_people_ew(store_path: Path, home: Home) -> Iterator[Edgewise]:
    with walker(store_path, "no-people", home) as ew:
        yield ew
