"""Seed the demo with real walks, so a first look at the UI has agents, sessions, answers and receipts.

Two agents, two grants per world (demo/worlds.py). ``demo`` sees the whole graph; ``demo-scoped`` sees
less: in world v1 no people and no ticket bodies (scopes/no-people.toml), in world v2 the crew's side
and nothing of the owner's private Leadership project (bench/v2/scope-crew.toml). Each walks a few
public questions by hand (the walks in questions.toml), answers with the ids it used, and ends. Some
of the scoped agent's steps are refused, which is the point: the refusal is in the receipts.
"""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import suppress
from pathlib import Path

from .. import audit
from ..grants import Grant, GrantError, Home, grant_for_store, grant_status, list_grants
from ..resources import shipped
from ..scope import Scope
from ..store import Store
from ..walker import Edgewise, EdgewiseError
from .questions import Question, load_questions
from .worlds import V1, World

# World v1's agents by scope id, and their walks: the names the v1 quick start uses.
AGENTS = {agent: scope.stem for agent, scope in V1.agents.items()}
WALKS = V1.walks
REFUSED = "I can't see that with this grant."


def ensure_grants(
    home: Home, store: Path, scopes: Path | Mapping[str, Path], ttl_seconds: float = 8 * 3600
) -> dict[str, Grant]:
    """An active grant per demo agent, reused while it lasts. ``scopes`` maps each agent to its scope
    file, or is the folder that holds world v1's scope files."""
    files = (
        {agent: scopes / f"{scope}.toml" for agent, scope in AGENTS.items()}
        if isinstance(scopes, Path)
        else scopes
    )
    grants: dict[str, Grant] = {}
    with Store.open(store, read_only=True) as st:
        store_id = st.meta.store_id
    for agent, scope_file in files.items():
        path = home.grant_path(agent, Scope.load(scope_file).id, store_id)
        if path.exists():
            try:
                existing = Grant.load(path)
                if grant_status(home, existing) == "active":
                    grants[agent] = existing
                    continue
            except GrantError:
                pass
        grants[agent] = grant_for_store(
            home, store, agent=agent, scope_path=scope_file, ttl_seconds=ttl_seconds
        )
    return grants


def store_regions(home: Home, store: Path, folder: Path) -> list[str]:
    """Store the region of each scope file in ``folder`` that fits the store and is not stored yet (or no
    longer matches its rule), and return the ids of the regions written.

    ``edgewise grant issue`` writes a scope's region into the store the first time, and a running server
    holds the store, so a grant on a new scope could not be issued while the demo serves. Stored here,
    before the demo serves, those grants only read the store. A later run reads, finds them all and
    writes nothing. A scope file written for another schema is passed over."""
    from ..region import ensure
    from ..scope import ScopeError, compile_scope

    with Store.open(store, read_only=True) as st:
        schema = st.schema
    written: list[str] = []
    for file in sorted(folder.glob("*.toml")):
        try:
            compiled = compile_scope(Scope.load(file), schema)
        except ScopeError:
            continue
        found, wrote = ensure(store, compiled, home=home)
        if wrote:
            written.append(found.id)
    return written


def walk(ew: Edgewise, q: Question) -> str | None:
    """Walk one question by hand; return the answer id, or None if nothing could be cited. A question
    file's ``neighbors`` step is a walk without a goal: every allowed link of that node."""
    s = ew.start(q.question)
    for step in q.walk:
        try:
            if step.find is not None:
                ew.find(step.find, k=5, session=s)
            else:
                ew.walk(step.neighbors or "", types=list(step.types) if step.types else None, session=s)
        except EdgewiseError:
            continue  # a refused step is part of the record
    cites = [i for i in q.needs if i in s.seen]
    answer = q.answer if len(cites) == len(q.needs) else REFUSED
    return ew.answer(answer, cites, session=s).answer_id


def ask_for_hidden(ew: Edgewise, node: str) -> str | None:
    """Ask straight for a node outside the grant's region: the walk is refused, and the answer says so."""
    s = ew.start(f"What is {node} working on?")
    with suppress(EdgewiseError):  # refused, and recorded
        ew.walk(node, session=s)
    return ew.answer(REFUSED, [], session=s).answer_id


def seeded(home: Home, grants: Mapping[str, Grant]) -> bool:
    """Whether a demo agent has already answered on this store, under any grant this home holds for it."""
    store_ids = {g.store_id for g in grants.values()}
    tokens = {g.token_id for g in list_grants(home) if g.store_id in store_ids}
    return any(r.decision == "RESULT" and r.token_id in tokens for r in audit.read_receipts(home.audit_path))


def seed(home: Home, store: Path, world: World | Path = V1) -> int:
    """Run a world's demo walks on its store (world v1's, with its scope files from this folder, when
    ``world`` is a folder). Returns how many sessions were recorded: none when this store was seeded in
    this home before."""
    if isinstance(world, Path):
        grants = ensure_grants(home, store, world)
        world = V1
    else:
        grants = ensure_grants(home, store, {agent: shipped(f) for agent, f in world.agents.items()})
    if seeded(home, grants):
        return 0
    questions = {q.id: q for q in load_questions()}
    first = next(iter(world.agents))
    count = 0
    for agent, ids in world.walks.items():
        with Edgewise.open(store, grant=grants[agent], home=home) as ew:
            for qid in ids:
                walk(ew, questions[qid])
                count += 1
            if world.hidden is not None and agent != first:
                ask_for_hidden(ew, world.hidden)
                count += 1
    return count
