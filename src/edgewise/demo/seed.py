"""Seed the demo with real walks, so a first look at the UI has agents, sessions, answers and receipts.

Two agents, two grants: ``demo`` sees the whole graph (scopes/open.toml); ``demo-scoped`` sees no people
and no ticket bodies (scopes/no-people.toml). Each walks a few public questions by hand (the walks in
questions.toml), answers with the ids it used, and ends. The scoped agent's walk to a person is refused,
which is the point: the refusal is in the receipts.
"""

from __future__ import annotations

from pathlib import Path

from ..grants import Grant, GrantError, Home, grant_for_store, grant_status
from ..walker import Edgewise, EdgewiseError
from .questions import Question, load_questions

AGENTS = {"demo": "open", "demo-scoped": "no-people"}
WALKS = {"demo": ["q09", "q13", "q06"], "demo-scoped": ["q16", "q15"]}


def ensure_grants(home: Home, store: Path, scopes: Path, ttl_seconds: float = 8 * 3600) -> dict[str, Grant]:
    grants: dict[str, Grant] = {}
    for agent, scope in AGENTS.items():
        path = home.grant_path(agent, scope)
        if path.exists():
            try:
                existing = Grant.load(path)
                if grant_status(home, existing) == "active":
                    grants[agent] = existing
                    continue
            except GrantError:
                pass
        grants[agent] = grant_for_store(
            home, store, agent=agent, scope_path=scopes / f"{scope}.toml", ttl_seconds=ttl_seconds
        )
    return grants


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
    answer = q.answer if len(cites) == len(q.needs) else "I can't see that with this grant."
    return ew.answer(answer, cites, session=s).answer_id


def seed(home: Home, store: Path, scopes: Path) -> int:
    """Run the demo walks. Returns how many sessions were recorded."""
    grants = ensure_grants(home, store, scopes)
    questions = {q.id: q for q in load_questions()}
    count = 0
    for agent, ids in WALKS.items():
        with Edgewise.open(store, grant=grants[agent], home=home) as ew:
            for qid in ids:
                walk(ew, questions[qid])
                count += 1
    return count
