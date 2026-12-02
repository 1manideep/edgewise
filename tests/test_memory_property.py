"""Property tests for shares (docs/specs/one-memory-many-ais.md section 3.6): random workspaces with a
private project, two to four AI clients with random regions that always exclude it, a memory holding
random notes planted past ``remember`` (on private nodes, on nodes outside every region, under a forged
author, on another store), and random sets of shares. What each reader is shown is read the way the walker
will read it on every call: its live shares checked one by one, then the notes on its own region's nodes.

* **Property 1, exactly the author's notes.** Adding the share (r, a) shows r exactly a's notes on r's
  nodes, on this store, and moves nothing any other reader is shown (the notes half of property 2).
* **Property 3, the private project, never.** For every reader and every share set, no note shown is on
  a private node, and the one visibility rule drops every such note even from a query that returns them
  all. The private set comes from the graph, with the bench's own ``homes`` and ``private_ids``.
* **Property 4, revocation is immediate.** Through any sequence of shares and revokes, every reader's
  very next check shows exactly what the shares then live allow, through one reader that is never reopened
  by hand.

The rest of section 3.6 (the remember half of property 3, the tool half of property 2, properties 5 and
6) needs the walker, and lands with steps 4 to 6. The number of cases is the ``EDGEWISE_PROPERTY_EXAMPLES``
setting, 1000 by default.
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
import relate
from hypothesis import HealthCheck, event, given, settings
from hypothesis import strategies as st
from ratchet_core import WorkloadIdentity

from edgewise import HashEmbedder, Home, Schema, Store, memory, region, shares
from edgewise.audit import verify as audit_verify
from edgewise.demo.generate_v2 import private_ids
from edgewise.demo.world_v2 import PRIVATE
from edgewise.grants import issue_grant, load_agent, new_agent
from edgewise.memory import GENESIS, MemoryReader, note_digest
from edgewise.scope import Scope, compile_scope
from edgewise.shares import ShareError
from tests.conftest import DIMS

EXAMPLES = int(os.environ.get("EDGEWISE_PROPERTY_EXAMPLES", "1000"))
AGENTS = ("claude-code", "claude", "chatgpt", "gemini")
FORGED = "mallory"  # an author no client is: notes planted under a name nobody holds
ELSEWHERE = "another-store"
PUBLIC = ("QRY", "LNT")
# A workspace shaped like world v2, small: what ``homes`` needs (every ticket and doc in one project, a
# decision made in at most one ticket, a commit fixing tickets of one project) and two links that cross
# projects, so regions can run up against the private one.
SCHEMA = Schema.from_toml(f"""
[store]
name = "share property workspace"
embedding_model = "edgewise/hash-v1-{DIMS}"
embedding_dimensions = {DIMS}
analyzer = "english"

[labels.Project]
key = "key"
properties = {{ key = "string" }}
title = ["key"]

[labels.Ticket]
key = "key"
properties = {{ key = "string" }}
title = ["key"]

[labels.Doc]
key = "path"
properties = {{ path = "string" }}
title = ["path"]

[labels.Decision]
key = "id"
properties = {{ id = "string" }}
title = ["id"]

[labels.Commit]
key = "sha"
properties = {{ sha = "string" }}
title = ["sha"]

[relationships]
IN_PROJECT = {{ from = ["Ticket", "Doc"], to = ["Project"] }}
DECIDED_IN = {{ from = ["Decision"], to = ["Ticket"] }}
FIXES      = {{ from = ["Commit"], to = ["Ticket"] }}
BLOCKS     = {{ from = ["Ticket"], to = ["Ticket"] }}
REFERENCES = {{ from = ["Ticket", "Doc"], to = ["Doc"] }}
""")
LABELS = sorted(SCHEMA.labels)
RELS = sorted(SCHEMA.relationships)
# The exclude every client scope carries, as in scopes/v2 (bench-v2 spec section 3.5).
EXCLUDE = f"""
[region.exclude]
start = ["Project:{PRIVATE}"]
depth = 2
relationships = {{ IN_PROJECT = "in", DECIDED_IN = "in", FIXES = "in" }}
"""

Pair = tuple[str, str]


@dataclass(frozen=True)
class Planted:
    seq: int
    author: str
    about: str
    store: str  # "" for the workspace's own store, whose id is only known once it is built

    @property
    def ref(self) -> str:
        return f"Note:N-{self.seq}"


@dataclass(frozen=True)
class Workspace:
    nodes: dict[str, str]  # node id to label
    edges: dict[str, list[Pair]]
    scopes: dict[str, str]  # agent to scope text
    notes: tuple[Planted, ...]
    shares: frozenset[Pair]  # live at the start
    dead: frozenset[Pair]  # shared once and revoked before the start
    fresh: Pair  # a pair in neither, for property 1

    @property
    def agents(self) -> list[str]:
        return list(self.scopes)

    @property
    def private(self) -> frozenset[str]:
        return private_of(self.edges)


def private_of(edges: dict[str, list[Pair]]) -> frozenset[str]:
    """The private project's home set, as the bench computes it. ``homes`` finds a project through what is
    in it, so a private project with nothing in it yet is added by name."""
    return private_ids({"edges": edges}) | {f"Project:{PRIVATE}"}


# Strategies --------------------------------------------------------------------------------------------


@st.composite
def graphs(draw: st.DrawFn) -> tuple[dict[str, str], dict[str, list[Pair]]]:
    projects = [PRIVATE, *draw(st.lists(st.sampled_from(PUBLIC), min_size=1, max_size=2, unique=True))]
    nodes = {f"Project:{p}": "Project" for p in projects}
    edges: dict[str, list[Pair]] = {rel: [] for rel in RELS}
    project_of: dict[str, str] = {}
    for i in range(draw(st.integers(1, 8))):
        nodes[f"Ticket:T{i}"] = "Ticket"
        project_of[f"Ticket:T{i}"] = draw(st.sampled_from(projects))
        edges["IN_PROJECT"].append((f"Ticket:T{i}", f"Project:{project_of[f'Ticket:T{i}']}"))
    tickets = sorted(project_of)
    docs = [f"Doc:d{i}" for i in range(draw(st.integers(0, 3)))]
    for doc in docs:
        nodes[doc] = "Doc"
        edges["IN_PROJECT"].append((doc, f"Project:{draw(st.sampled_from(projects))}"))
    for i in range(draw(st.integers(0, 4))):
        nodes[f"Decision:D{i}"] = "Decision"
        if draw(st.integers(0, 3)):  # three in four are made in a ticket
            edges["DECIDED_IN"].append((f"Decision:D{i}", draw(st.sampled_from(tickets))))
    for i in range(draw(st.integers(0, 3))):
        nodes[f"Commit:c{i}"] = "Commit"
        home = project_of[draw(st.sampled_from(tickets))]
        mine = [t for t in tickets if project_of[t] == home]
        for ticket in draw(st.lists(st.sampled_from(mine), min_size=1, max_size=2, unique=True)):
            edges["FIXES"].append((f"Commit:c{i}", ticket))
    blocks = draw(st.lists(st.tuples(st.sampled_from(tickets), st.sampled_from(tickets)), max_size=6))
    edges["BLOCKS"] = sorted({(a, b) for a, b in blocks if a != b})
    if docs:
        refs = draw(st.lists(st.tuples(st.sampled_from(tickets + docs), st.sampled_from(docs)), max_size=4))
        edges["REFERENCES"] = sorted({(a, b) for a, b in refs if a != b})
    return nodes, edges


@st.composite
def scope_text(draw: st.DrawFn, agent: str, nodes: dict[str, str], private: frozenset[str]) -> str:
    """A random region that never starts inside the private project and always excludes it."""
    labels = [label for label in LABELS if draw(st.integers(0, 3)) != 3]
    starts = sorted(n for n, label in nodes.items() if label in labels and n not in private)
    if not starts:
        labels = sorted({*labels, "Project"})
        starts = sorted(n for n, label in nodes.items() if label == "Project" and n not in private)
    lines = [f'id = "{agent}"', f"labels = {json.dumps(labels)}", "", "[relationships]"]
    for rel in RELS:
        allowed = draw(st.sampled_from([None, "out", "in", "both", "both"]))
        if allowed:
            lines.append(f'{rel} = "{allowed}"')
    start = draw(st.lists(st.sampled_from(starts), min_size=1, max_size=2, unique=True))
    lines += ["", "[region]", f"start = {json.dumps(start)}", f"depth = {draw(st.integers(1, 4))}"]
    return "\n".join(lines) + "\n" + EXCLUDE


@st.composite
def workspaces(draw: st.DrawFn) -> Workspace:
    nodes, edges = draw(graphs())
    private = private_of(edges)
    agents = draw(st.lists(st.sampled_from(AGENTS), min_size=2, max_size=4, unique=True))
    scopes = {agent: draw(scope_text(agent, nodes, private)) for agent in agents}
    abouts = st.one_of(st.sampled_from(sorted(nodes)), st.sampled_from(["Ticket:T99", "Note:N-1"]))
    authors = st.one_of(st.sampled_from(agents), st.just(FORGED))
    stores = st.integers(0, 7).map(lambda n: ELSEWHERE if n == 0 else "")
    picks = draw(st.lists(st.tuples(authors, abouts, stores), max_size=25))
    notes = tuple(Planted(seq, *pick) for seq, pick in enumerate(picks, start=1))
    pairs = [(r, a) for r in agents for a in agents if r != a]
    fresh = draw(st.sampled_from(pairs))
    rest = [p for p in pairs if p != fresh]
    live = draw(st.sets(st.sampled_from(rest))) if rest else set()
    dead = draw(st.sets(st.sampled_from(rest))) - live if rest else set()
    return Workspace(nodes, edges, scopes, notes, frozenset(live), frozenset(dead), fresh)


# The world under test ----------------------------------------------------------------------------------


@dataclass
class World:
    ws: Workspace
    home: Home
    store_id: str
    members: dict[str, frozenset[str]]
    identities: dict[str, WorkloadIdentity]  # each reader's key, held for its life as a walker holds it
    live: set[Pair] = field(default_factory=set)

    def share(self, reader: str, author: str) -> shares.Share:
        made = shares.issue(self.home, reader=reader, author=author, store_id=self.store_id, ttl_seconds=3600)
        shares.add(self.home, made)
        self.live.add((reader, author))
        return made

    def revoke(self, reader: str, author: str) -> None:
        found = shares.current(self.home, reader, author)
        assert found is not None
        shares.revoke(self.home, found.id)
        self.live.discard((reader, author))

    def seen(self, reader: str, notes: MemoryReader) -> set[str]:
        """What ``reader`` is shown, read as the walker reads it on each call (section 3.2)."""
        identity = self.identities[reader]
        live = shares.live(self.home, reader=reader, identity=identity, store_id=self.store_id)
        notes.refresh()
        authors = {reader, *(s.author for s in live)}
        return {n.ref for n in notes.notes_about(self.store_id, self.members[reader], authors)}

    def expected(self, reader: str) -> set[str]:
        """The rule of section 3.1 over the planted notes, from the share set this test keeps itself."""
        return {
            n.ref
            for n in self.ws.notes
            if not n.store
            and n.about in self.members[reader]
            and (n.author == reader or (reader, n.author) in self.live)
        }


@pytest.fixture(scope="module")
def empty_memory(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """An empty memory store, made once and copied into each example's home (the store is relocatable,
    appendix A.13): making one costs as much as the rest of an example."""
    return memory.create(Home(tmp_path_factory.mktemp("memory") / "home"))


@contextmanager
def built(ws: Workspace, empty_memory: Path) -> Iterator[World]:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        home = Home(root / "home")
        compiled = {a: compile_scope(Scope.from_toml(text), SCHEMA) for a, text in ws.scopes.items()}
        with Store.create(root / "w.rl", SCHEMA, HashEmbedder(DIMS)) as st_:
            for label in LABELS:
                rows = [
                    {SCHEMA.label(label).key: n.split(":", 1)[1]}
                    for n, lab in ws.nodes.items()
                    if lab == label
                ]
                if rows:
                    st_.add_nodes(label, rows)
            for rel, pairs in ws.edges.items():
                if pairs:
                    st_.add_edges(rel, pairs)
            first = next(iter(compiled.values()))
            # The exclude every scope carries reaches exactly the private set homes() computes.
            assert region.excluded(st_, first) == ws.private
            for scope in compiled.values():
                region.write(st_, scope, region.compute(st_, scope))
            # Each reader's nodes, read back as the walker reads them: the stored region, digest checked.
            members = {a: region.open_region(st_, scope)[1] for a, scope in compiled.items()}
            store_id = st_.meta.store_id
        for agent, text in ws.scopes.items():
            new_agent(home, agent)
            issue_grant(
                home,
                store_id=store_id,
                agent=agent,
                scope=Scope.from_toml(text),
                scope_toml=text,
                ttl_seconds=3600,
            )
        shutil.copytree(empty_memory, memory.store_path(home))
        plant(home, ws.notes, store_id)
        world = World(ws, home, store_id, members, {a: load_agent(home, a) for a in ws.agents})
        for reader, author in sorted(ws.dead | ws.shares):
            world.share(reader, author)
        for reader, author in sorted(ws.dead):
            world.revoke(reader, author)
        yield world


def plant(home: Home, notes: tuple[Planted, ...], store_id: str) -> None:
    """Notes put straight into the memory, well chained but past every check ``remember`` makes."""
    if not notes:
        return
    rows, prev = [], GENESIS
    for n in notes:
        fields: dict[str, Any] = {
            "seq": n.seq,
            "id": f"N-{n.seq}",
            "about": n.about,
            "about_label": n.about.split(":", 1)[0],
            "store": n.store or store_id,
            "author": n.author,
            "fingerprint": "f" * 16,
            "token_id": "t" * 32,
            "region": "planted@000000000000",
            "at": 1_796_306_520_000 + n.seq,
            "text": f"planted note {n.seq}",
            "prev": prev,
        }
        fields["digest"] = prev = note_digest(fields)
        rows.append(fields)
    conn = relate.connect(str(memory.store_path(home)))
    try:
        conn.autocommit = False
        conn.execute("UNWIND $rows AS r CREATE (n:Note) SET n = r", {"rows": rows})
        conn.commit()
    finally:
        conn.close()
    memory._write_head(home, rows[-1]["seq"], prev)


def describe(world: World) -> None:
    ws = world.ws
    private_notes = [n for n in ws.notes if n.about in ws.private]
    event("notes: a planted note is on a private node" if private_notes else "notes: none on a private node")
    reachable = any(ws.private & world.members[a] for a in ws.agents)
    event("regions: one holds a private node (a bug)" if reachable else "regions: none holds a private node")


SLOW = settings(
    max_examples=EXAMPLES,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large],
)


# The properties ----------------------------------------------------------------------------------------


@SLOW
@given(ws=workspaces())
def test_a_share_adds_exactly_the_authors_notes_on_the_readers_nodes(
    ws: Workspace, empty_memory: Path
) -> None:
    reader, author = ws.fresh
    with built(ws, empty_memory) as world, MemoryReader(world.home) as notes:
        describe(world)
        before = {agent: world.seen(agent, notes) for agent in ws.agents}
        for agent in ws.agents:
            assert before[agent] == world.expected(agent)
        world.share(reader, author)
        after = {agent: world.seen(agent, notes) for agent in ws.agents}
        mine = {
            n.ref for n in ws.notes if not n.store and n.author == author and n.about in world.members[reader]
        }
        assert after[reader] - before[reader] == mine
        assert before[reader] <= after[reader]
        for other in ws.agents:
            if other != reader:
                assert after[other] == before[other]
        event(f"the share showed {'no' if not mine else 'some'} notes")


@SLOW
@given(ws=workspaces())
def test_no_share_ever_shows_a_note_on_the_private_project(ws: Workspace, empty_memory: Path) -> None:
    with built(ws, empty_memory) as world, MemoryReader(world.home) as notes:
        describe(world)
        on_private = {n.ref for n in ws.notes if n.about in ws.private}
        for agent in ws.agents:
            assert not world.members[agent] & ws.private
            assert not world.seen(agent, notes) & on_private
        everyone = [(r, a) for r in ws.agents for a in ws.agents if r != a and (r, a) not in world.live]
        for reader, author in everyone:
            world.share(reader, author)
        every_note = notes.all_notes()  # a notes query that returns everything, private notes included
        for agent in ws.agents:
            assert not world.seen(agent, notes) & on_private
            authors = {agent, *ws.agents, FORGED}
            for n in every_note:
                if memory.visible(
                    n, reader=agent, store_id=world.store_id, members=world.members[agent], authors=authors
                ):
                    assert n.about not in ws.private


ops = st.lists(st.tuples(st.sampled_from(["add", "revoke"]), st.integers(0, 11)), min_size=1, max_size=8)


@SLOW
@given(ws=workspaces(), steps=ops)
def test_a_revoke_holds_on_the_very_next_check(
    ws: Workspace, steps: list[tuple[str, int]], empty_memory: Path
) -> None:
    pairs = [(r, a) for r in ws.agents for a in ws.agents if r != a]
    with built(ws, empty_memory) as world, MemoryReader(world.home) as notes:  # opened once, never again
        for agent in ws.agents:
            assert world.seen(agent, notes) == world.expected(agent)
        for op, pick in steps:
            reader, author = pairs[pick % len(pairs)]
            if op == "add" and (reader, author) in world.live:
                with pytest.raises(ShareError, match="already reads"):
                    world.share(reader, author)
                event("add: refused while the pair is shared")
            elif op == "add":
                world.share(reader, author)
            elif (reader, author) in world.live:
                world.revoke(reader, author)
                event("revoke: a live share")
            else:
                continue
            for agent in ws.agents:
                assert world.seen(agent, notes) == world.expected(agent)
        assert audit_verify(world.home.audit_path).ok
