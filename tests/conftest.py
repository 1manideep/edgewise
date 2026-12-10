"""A small made-up workspace for tests. Every name and fact here is invented."""

from __future__ import annotations

import re
import socket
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


# The embedding model, fetched before collection --------------------------------------------------------
#
# Tests that need the real model decide to skip when their module is imported, with
# ``skipif(not _model_cached())``. Fetched later (the first test that embeds would), a first run on a fresh
# machine skipped them all and reported green, and only a second run ran them. So the model is fetched
# here, before any test module is imported. Without a network it cannot be, and those tests skip with a
# reason that says so. ``-m "not model"`` deselects them and fetches nothing.

MODEL_FETCH: dict[str, str] = {}  # "state": on disk | fetched | missing | not needed; "why", "took"

# Run in a child process: a download that hangs is killed with it, and leaves no thread in this one.
# On failure it prints the first cause, in one line, as the reason.
_FETCH = """
import sys
from pathlib import Path
from edgewise.demo.firstrun import fetch_model, schema_model
try:
    fetch_model(*schema_model(Path(sys.argv[1])), print)
except Exception as e:
    while e.__cause__ is not None:
        e = e.__cause__
    print(f"{type(e).__name__}: {e}".splitlines()[0][:160], file=sys.stderr)
    sys.exit(1)
"""


def _model_on_disk() -> bool:
    from edgewise.embed import default_cache_dir

    return any(default_cache_dir().glob("models--*bge-small-en-v1.5*"))


def _fetch_model(config: pytest.Config) -> None:
    import os
    import subprocess
    import sys
    import time

    from edgewise.demo.firstrun import model_timeout
    from edgewise.embed import default_cache_dir, hosts_to_allow

    if _model_on_disk():
        MODEL_FETCH["state"] = "on disk"
        return
    if hasattr(config, "workerinput") or "not model" in (config.option.markexpr or ""):
        MODEL_FETCH["state"] = "not needed"
        return
    paths = [str(ROOT / "src"), *filter(None, os.environ.get("PYTHONPATH", "").split(os.pathsep))]
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(paths)}
    began = time.monotonic()
    try:
        done = subprocess.run(
            [sys.executable, "-c", _FETCH, str(ROOT / "world-v2.schema.toml")],
            env=env,
            capture_output=True,
            text=True,
            timeout=model_timeout() + 30,
        )
        last = (done.stderr.strip() or done.stdout.strip()).splitlines()[-1:] or [f"exit {done.returncode}"]
        why = last[0]
    except subprocess.TimeoutExpired:
        why = f"no answer in {model_timeout():.0f} s"
    MODEL_FETCH["took"] = f"{time.monotonic() - began:.1f} s"
    if _model_on_disk():
        MODEL_FETCH["state"] = "fetched"
        return
    MODEL_FETCH["state"] = "missing"
    MODEL_FETCH["why"] = (
        f"the embedding model could not be downloaded before the run ({why}); it needs a network that "
        f"reaches {hosts_to_allow()}, once, and then lives in {default_cache_dir()}"
    )


def pytest_configure(config: pytest.Config) -> None:
    _fetch_model(config)


# The two tiers -----------------------------------------------------------------------------------------
#
# ``pytest`` runs everything. ``pytest -m "not slow"`` is the fast tier: everything except the tests that
# tests/slow_tests.txt lists, each with its measured time. The list is the one place the slow tier is
# chosen, by measurement, so no test file changes when a test joins or leaves it; test_tiers.py checks
# that every entry still names a real test.

SLOW_TESTS = Path(__file__).with_name("slow_tests.txt")


def slow_entries(path: Path = SLOW_TESTS) -> list[str]:
    """The entries of the slow list, in order: a test id (``tests/test_x.py::test_y[case]``), a test id
    without its parameters (every case of it), or a test file (every test in it). Comments are left out."""
    lines = (line.split("#", 1)[0].strip() for line in path.read_text().splitlines())
    return [line for line in lines if line]


def is_slow(nodeid: str, entries: set[str]) -> bool:
    """Whether the slow list names the test ``nodeid``: itself, all of its cases, or its whole file."""
    return nodeid in entries or nodeid.split("[", 1)[0] in entries or nodeid.split("::", 1)[0] in entries


def pytest_report_header(config: pytest.Config) -> list[str]:
    state = MODEL_FETCH.get("state", "not checked")
    took = f" in {MODEL_FETCH['took']}" if "took" in MODEL_FETCH else ""
    model = f"embedding model: {state}{took}" + (f": {MODEL_FETCH['why']}" if "why" in MODEL_FETCH else "")
    tier = f"slow tier: the {len(slow_entries())} entries in tests/slow_tests.txt"
    return [
        model,
        tier + (", left out by -m 'not slow'" if "not slow" in (config.option.markexpr or "") else ""),
    ]


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Marks the slow tier. When the model could not be fetched, each test that skips for want of it
    says so."""
    entries = set(slow_entries())
    for item in items:
        if is_slow(item.nodeid, entries):
            item.add_marker(pytest.mark.slow)
    if MODEL_FETCH.get("state") != "missing":
        return
    reason = f"{MODEL_FETCH['why']}. This test needs it."
    for item in items:
        skips = [m for m in item.iter_markers("skipif") if m.args and m.args[0] is True]
        if any("model" in str(m.kwargs.get("reason", "")) for m in skips):
            item.add_marker(pytest.mark.skipif(True, reason=reason), append=False)


@pytest.fixture(autouse=True)
def _ports_look_free(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """A command that serves holds its port before it builds anything and serves on that socket
    (``edgewise.ports``). Here the held socket is a free port on 127.0.0.1, so whether this machine has a
    demo on 7470 does not decide a test, and ``serve_on`` calls ``uvicorn.run``, which the tests that run
    such a command stub. tests/test_port_check.py runs the real ones."""
    if request.node.path.name == "test_port_check.py":
        yield
        return
    import edgewise.ports

    real_listen = edgewise.ports.listen_socket
    held: list[socket.socket] = []

    def listen(host: str, port: int) -> socket.socket:
        held.append(real_listen("127.0.0.1", 0))
        return held[-1]

    def serve_on(app: Any, sock: socket.socket, **config: Any) -> None:
        import uvicorn

        sock.close()
        uvicorn.run(app, **config)

    monkeypatch.setattr("edgewise.ports.port_in_use", lambda host, port: False)
    monkeypatch.setattr("edgewise.ports.listen_socket", listen)
    monkeypatch.setattr("edgewise.ports.serve_on", serve_on)
    yield
    for sock in held:
        sock.close()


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
