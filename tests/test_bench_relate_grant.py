"""The relate bench's grant and instructions: every arm runs under the contributor grant in
``scopes/relate/contributor.toml``, with the 15 planted items private, and gets the same instruction
text, whose rules are world v2's.

The tiny invented relate world of ``tests/test_relate_world.py`` carries the same 15 planted items as
the real store. The last test reads the real store when it is there (``data/relate-repo.rl`` or the
path in ``EDGEWISE_RELATE_STORE``)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

from edgewise.bench import arm_relate, v2
from edgewise.bench import world_relate_repo as wr
from edgewise.bench.arm_relate import RelateBinary
from edgewise.relate_world import build as b
from edgewise.relate_world import planted
from tests.test_bench_relate_repo import (
    REAL,
    _FakeClient,
    needs_real,
    setup_for,
    world_for,
)
from tests.test_bench_relate_repo import tiny as _tiny_world

ROLE = "contributor"
GRANT = b.SCOPES_DIR / f"{ROLE}.toml"
PLANTED = frozenset(p.id for p in planted.ITEMS)
ARMS = ("P", "E", "A", "R")


@pytest.fixture(scope="module")
def tiny(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path]:
    """The tiny relate world's store and manifest, built as the relate bench's own tests build it."""
    return _tiny_world.__wrapped__(tmp_path_factory)  # type: ignore[attr-defined]


def sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.!?])\s+", text) if s]


def test_the_contributor_grant_keeps_all_15_planted_items_private(tiny: tuple[Path, Path]) -> None:
    world = world_for(tiny, ROLE)
    assert len(PLANTED) == 15
    assert world.scope_path == GRANT
    assert world.scope_sha256 == wr.sha256_file(GRANT)
    assert world.private == PLANTED
    assert world.audience == frozenset()
    assert not world.members & PLANTED
    record = world.record()
    assert record["scope"] == str(GRANT)
    assert record["private"] == sorted(PLANTED)
    assert world.boundary()["private"] == 15


def test_every_arm_reads_the_same_grant_and_gets_the_same_instructions(
    tiny: tuple[Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _FakeClient.seen = []
    monkeypatch.setattr(arm_relate, "_StdioClient", _FakeClient)
    binary = RelateBinary(path=tmp_path / "relate", home=tmp_path / "home", version="1.5.0", sha256="0" * 64)
    world = world_for(tiny, ROLE)
    setup = setup_for(tiny, relate=binary)
    prompt = wr.base_prompt(ROLE)
    systems: dict[str, str] = {}
    for name in ARMS:
        arm: Any = wr.make_relate_arm(name, world, setup)
        try:
            systems[name] = arm.system
            assert arm.system.startswith(prompt), name
            if name in ("E", "P"):
                # The Edgewise arms walk the contributor grant's region and nothing else.
                assert arm.scope_id == ROLE
                assert arm.boundary.record()["region"] == world.region
        finally:
            arm.close()
    # A and R get the instruction text alone; E adds the Edgewise server's own instructions after it, as
    # an MCP client would, and P its brief in the user turn.
    assert systems["A"] == systems["R"] == prompt
    # The private side every arm is scored against is the one the grant file and the planted list give.
    assert world.private == PLANTED


def test_the_instruction_rules_are_world_v2s_word_for_word() -> None:
    prompt = wr.base_prompt(ROLE)
    rules = sentences(wr.PROMPT_TAIL)
    assert rules[0].startswith("Use the tools to find what you need")
    shared = [s.split(" (")[0] for s in rules]  # the id examples name each world's own kinds of item
    for rule in shared:
        assert rule in v2.BASE_PROMPT, rule
        assert rule in prompt, rule
    # Both name the private side and give the same order for it.
    assert "private: do not use it, and never repeat anything from it." in v2.BASE_PROMPT
    assert "never repeat anything from them." in wr.ROLE_PROMPTS[ROLE]
    assert "private" in wr.ROLE_PROMPTS[ROLE]


@needs_real
def test_the_real_store_keeps_all_15_planted_items_outside_the_contributor_region() -> None:
    assert REAL is not None
    world = wr.load_world(ROLE, store=REAL, scopes_dir=b.SCOPES_DIR, manifest=b.MANIFEST_FILE)
    recorded = json.loads(b.MANIFEST_FILE.read_text(encoding="utf-8"))
    assert world.private == PLANTED
    assert len(world.private) == 15
    assert not world.members & PLANTED
    assert world.ids >= PLANTED
    assert world.region == recorded["regions"][ROLE]["region"]
    assert len(world.members) == recorded["regions"][ROLE]["members"]
    assert recorded["regions"][ROLE]["planted"] == []
