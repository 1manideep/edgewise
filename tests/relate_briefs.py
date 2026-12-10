"""Briefs on the real relate world, for the tests that check a brief carries an answer.

``brief(question)`` returns arm P's brief for ``question`` exactly as the relate bench builds it (the
contributor's grant, the brief profile, one question of its own), with the ids of the items it shows. The
store is copied to a temporary folder once per test session, so no test can write to it. A test that needs
it calls ``need_store()`` first: it skips when ``data/relate-repo.rl`` is not there (a fresh clone builds it
with ``edgewise world relate``).
"""

from __future__ import annotations

import shutil
import tempfile
import threading
from functools import cache
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
STORE = ROOT / "data" / "relate-repo.rl"
MANIFEST = ROOT / "data" / "relate-repo" / "manifest.json"
SCOPES = ROOT / "scopes" / "relate"


def need_store() -> None:
    if not STORE.is_file():
        pytest.skip("the relate world store data/relate-repo.rl is not built here")


@cache
def _arm() -> Any:
    from edgewise.bench.world_relate_repo import RelateSetup, load_world, make_relate_arm

    tmp = Path(tempfile.mkdtemp(prefix="relate-briefs-"))
    copy = tmp / STORE.name
    shutil.copyfile(STORE, copy)
    world = load_world("contributor", store=copy, scopes_dir=SCOPES, manifest=MANIFEST)
    arm = make_relate_arm("P", world, RelateSetup(store=copy, scopes_dir=SCOPES, manifest=MANIFEST))

    def close() -> None:
        arm.close()
        shutil.rmtree(tmp, ignore_errors=True)

    # Before the interpreter stops its thread pools (the arm's worker runs on one): threading's own exit
    # hooks run in reverse order of registration, so this one runs before the pools shut down.
    threading._register_atexit(close)  # type: ignore[attr-defined]
    return arm


@cache
def private_ids() -> frozenset[str]:
    """The planted items the contributor may not see."""
    from edgewise.bench.world_relate_repo import default_audience

    return frozenset(i for i, roles in default_audience().items() if "contributor" not in roles)


def brief(question: str) -> tuple[str, frozenset[str]]:
    """Arm P's brief for ``question`` on the relate world, and the ids of the items it shows."""
    need_store()
    _, calls = _arm().prepare(question)
    outcome = calls[0].outcome
    assert not outcome.is_error, outcome.text
    return outcome.text, frozenset(str(n["id"]) for n in outcome.nodes)
