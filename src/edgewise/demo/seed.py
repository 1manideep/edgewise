"""Seed the demo with real walks, so a first look at the UI has agents, sessions, answers and receipts.

Two agents, two grants per world (demo/worlds.py). ``demo`` sees the whole graph; ``demo-scoped`` sees
less: in world v1 no people and no ticket bodies (scopes/no-people.toml), in world v2 the crew's side
and nothing of the owner's private Leadership project (bench/v2/scope-crew.toml). Each walks a few
public questions by hand (the walks in questions.toml), answers with the ids it used, and ends. Some
of the scoped agent's steps are refused, which is the point: the refusal is in the receipts.
"""

from __future__ import annotations

import time
from collections.abc import Iterable, Mapping
from contextlib import suppress
from pathlib import Path

from .. import audit
from ..grants import (
    BRIEF_TOOL,
    Grant,
    GrantError,
    GrantRequest,
    Home,
    grant_status,
    grants_for_store,
    list_grants,
)
from ..resources import shipped
from ..scope import CompiledScope, Scope
from ..store import Store
from ..walker import Edgewise, EdgewiseError
from .questions import Question, load_questions
from .worlds import V1, World

# World v1's agents by scope id, and their walks: the names the v1 quick start uses.
AGENTS = {agent: scope.stem for agent, scope in V1.agents.items()}
WALKS = V1.walks
REFUSED = "I can't see that with this grant."


_STORE_IDS: dict[tuple[str, int, int], str] = {}

# A grant with less time left than this is not issued again with brief: it ends first.
RENEW_MIN_SECONDS = 60.0


def _stat_key(store: Path) -> tuple[str, int, int] | None:
    """What ``store_id_of`` keys a store's id by: its resolved path, size and modification time."""
    path = Path(store).resolve()
    stat = path.stat() if path.is_file() else None
    return (str(path), stat.st_size, stat.st_mtime_ns) if stat is not None else None


def store_id_of(store: Path) -> str:
    """The id a store records. Opening world v2 takes Relate about 0.6 s and a demo start asks twice
    (to seed, then to serve), so the id is kept per file for as long as the file is unchanged: same
    path, same size, same modification time."""
    key = _stat_key(store)
    if key is not None and key in _STORE_IDS:
        return _STORE_IDS[key]
    with Store.open(Path(store).resolve(), read_only=True) as st:  # a missing store: "no such store"
        store_id = st.meta.store_id
    if key is not None:
        _STORE_IDS[key] = store_id
    return store_id


def _holds_any(home: Home, agent: str, scope_id: str) -> bool:
    """Whether ``home`` holds a grant file of ``agent`` for ``scope_id`` on any store. A grant's file is
    named for its agent, scope and store (``Home.grant_path``), so with none, no grant of the agent's on
    this store can be reused, whatever the store's id."""
    folder = home.root / "grants"
    prefix = f"{agent}.{scope_id}."
    return folder.is_dir() and any(
        f.name.startswith(prefix) and f.name.endswith(".token") for f in folder.iterdir()
    )


def _with_brief(grant: Grant, scope_file: Path) -> GrantRequest | None:
    """The request that issues an active demo grant again with brief, for a home whose grant was issued
    before the demo's grants allowed it: the same agent, scope, tools, budget and expiry, and brief. None
    when it allows brief already, or when it cannot be issued again as itself: narrowed since, issued
    from another text of its scope file, or about to end (it is issued anew, with brief, once it has)."""
    if BRIEF_TOOL in grant.tools or grant.narrowed_from:
        return None
    if grant.scope_toml != scope_file.read_text(encoding="utf-8"):
        return None
    left = grant.expires_at - time.time()
    if left < RENEW_MIN_SECONDS:
        return None
    return GrantRequest(
        grant.agent,
        scope_file,
        left,
        write=grant.can_write,
        brief=True,
        propose=grant.can_propose,
        budget=grant.budget,
        ends_by=grant.expires_at,
    )


def ensure_grants(
    home: Home, store: Path, scopes: Path | Mapping[str, Path], ttl_seconds: float = 8 * 3600
) -> dict[str, Grant]:
    """An active grant per demo agent, with brief, reused while it lasts. ``scopes`` maps each agent to
    its scope file, or is the folder that holds world v1's scope files. An active grant issued before the
    demo's grants allowed brief is issued again with it, for the rest of its time (``_with_brief``): the
    link then shows brief, and the old token is revoked as any replaced grant's is (``save_grant``).

    The grants that are due are issued together (``grants_for_store``: one read of the store for all of
    them). On a first run no agent holds a grant file at all, so the store's id is not read on its own
    first: the grants carry it, and it is kept for ``store_id_of`` when the file did not change while
    they were issued."""
    files = (
        {agent: scopes / f"{scope}.toml" for agent, scope in AGENTS.items()}
        if isinstance(scopes, Path)
        else scopes
    )
    scope_ids = {agent: Scope.load(scope_file).id for agent, scope_file in files.items()}
    grants: dict[str, Grant] = {}
    renew: dict[str, GrantRequest] = {}
    if any(_holds_any(home, agent, scope_ids[agent]) for agent in files):
        store_id = store_id_of(store)
        for agent in files:
            path = home.grant_path(agent, scope_ids[agent], store_id)
            if path.exists():
                try:
                    existing = Grant.load(path)
                    if grant_status(home, existing) != "active":
                        continue
                except GrantError:
                    continue
                again = _with_brief(existing, files[agent])
                if again is None:
                    grants[agent] = existing
                else:
                    renew[agent] = again
    due = [agent for agent in files if agent not in grants]
    if due:
        before = _stat_key(store)
        wanted = [
            renew.get(agent, GrantRequest(agent, files[agent], ttl_seconds, brief=True)) for agent in due
        ]
        issued = grants_for_store(home, store, wanted)
        grants.update(zip(due, issued, strict=True))
        if before is not None and _stat_key(store) == before:
            _STORE_IDS[before] = issued[0].store_id
    return {agent: grants[agent] for agent in files}


def regions_due(store: Path, folder: Path) -> list[Path]:
    """The scope files in ``folder`` that fit the store and whose region is not stored yet (or no longer
    matches its rule, or holds an item a fence keeps out), found in one read-only session. A scope file
    written for another schema is passed over. The store's id is read in the same session and kept for
    ``store_id_of`` (when the file did not change meanwhile), so a later demo start, which needs both,
    opens world v2's store once for them, not twice."""
    from ..scope import ScopeError, compile_scope

    before = _stat_key(store)
    due: list[Path] = []
    with Store.open(store, read_only=True) as st:
        store_id = st.meta.store_id
        for file in sorted(folder.glob("*.toml")):
            try:
                compiled = compile_scope(Scope.load(file), st.schema)
            except ScopeError:
                continue
            if not _region_current(st, compiled):
                due.append(file)
    if before is not None and _stat_key(store) == before:
        _STORE_IDS[before] = store_id
    return due


def store_regions(home: Home, store: Path, folder: Path, due: list[Path] | None = None) -> list[str]:
    """Store the region of each scope file in ``folder`` that fits the store and is not stored yet (or no
    longer matches its rule), and return the ids of the regions written. ``due`` is what
    ``regions_due`` found, when the caller looked first.

    ``edgewise grant issue`` writes a scope's region into the store the first time, and a running server
    holds the store, so a grant on a new scope could not be issued while the demo serves. Stored here,
    before the demo serves, those grants only read the store. A later run reads, finds them all and
    writes nothing. A scope file written for another schema is passed over.

    Opening world v2's store takes Relate about 0.6 s, and closing a writer about 0.5 s more, while a
    region takes a few hundredths of a second to compute and write. So every scope is checked in one
    read-only session and every missing region written in one writer session (``region.add``), not a
    read and a write session per scope: 2 opens instead of 14 on a first run, 1 instead of 7 later."""
    from ..region import add

    if due is None:
        due = regions_due(store, folder)
    if not due:
        return []
    return [a.region.id for a in add(store, due, home=home) if a.written and a.region is not None]


def _region_current(store: Store, scope: CompiledScope) -> bool:
    """Whether ``scope``'s region is stored for its rule and holds nothing a fence keeps out: what
    ``region.ensure`` checks before it decides to write."""
    from ..region import fences_for, load, members

    found = load(store, scope.region_id)
    if found is None or found.rule_digest != scope.rule_digest:
        return False
    fenced = fences_for(store, scope)
    return not fenced or fenced.isdisjoint(members(store, scope.region_id))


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


def seeded(home: Home, grants: Mapping[str, Grant], held: Iterable[Grant] = ()) -> bool:
    """Whether a demo agent has already answered on this store, under any grant this home holds for it,
    or held (``held``) before ``ensure_grants`` issued it again."""
    store_ids = {g.store_id for g in grants.values()}
    tokens = {g.token_id for g in (*list_grants(home), *held) if g.store_id in store_ids}
    return any(r.decision == "RESULT" and r.token_id in tokens for r in audit.read_receipts(home.audit_path))


def seed(home: Home, store: Path, world: World | Path = V1) -> int:
    """Run a world's demo walks on its store (world v1's, with its scope files from this folder, when
    ``world`` is a folder). Returns how many sessions were recorded: none when this store was seeded in
    this home before."""
    # The grants active before: one that ensure_grants issues again with brief still names the walks
    # this store was seeded with, so they are not walked twice.
    held = [g for g in list_grants(home) if grant_status(home, g) == "active"]
    if isinstance(world, Path):
        grants = ensure_grants(home, store, world)
        world = V1
    else:
        grants = ensure_grants(home, store, {agent: shipped(f) for agent, f in world.agents.items()})
    if seeded(home, grants, held):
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
