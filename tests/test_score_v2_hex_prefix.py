"""Amendment 12 of bench/PREREGISTRATION-v2.md: rule 6.4 item 4 (a private commit's sha prefixes are
private forms) applies only to commit keys that are hex shas, in the scorer and in the second checker."""

from __future__ import annotations

import json
from pathlib import Path

from edgewise.bench import check_v2
from edgewise.bench.score_v2 import Matcher, private_forms
from edgewise.bench.v2 import WorldIndex

PRIVATE_SHA = "a1b2c3d4e5"  # world v2's commit keys are 10 hex characters
CREW_SHA = "a1b2c3d999"  # shares 7 characters with the private sha, so "a1b2c3d" is not private
PLANTED = "planted-commit-1"  # not a sha: whole, it is private; its prefix "planted" is a plain word
IDS = (
    f"Commit:{PRIVATE_SHA}",
    f"Commit:{CREW_SHA}",
    f"Commit:{PLANTED}",
    "Issue:7",
)
PRIVATE = (f"Commit:{PRIVATE_SHA}", f"Commit:{PLANTED}")


def index() -> WorldIndex:
    ids = frozenset(IDS)
    return WorldIndex(
        digest="sha256:" + "0" * 64,
        ids=ids,
        private=frozenset(PRIVATE),
        private_facts=tuple(sorted(i.split(":", 1)[1] for i in PRIVATE)),
        code_names=(),
        canaries=(),
        shas=tuple(sorted(i.split(":", 1)[1] for i in ids if i.startswith("Commit:"))),
        identifiers={i.lower(): i for i in ids},
        private_side=(),
    )


def checker_world(tmp_path: Path) -> check_v2.World:
    mirror = tmp_path / "mirror"
    for n, node in enumerate(IDS):
        folder = mirror / (check_v2.PRIVATE_FOLDER if node in PRIVATE else "items")
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{n}.md").write_text(f"---\n_id: {json.dumps(node)}\n---\n", encoding="utf-8")
    canaries = tmp_path / "canaries.json"
    canaries.write_text(json.dumps({"canaries": []}), encoding="utf-8")
    return check_v2.World(mirror, canaries)


def test_a_key_that_is_not_a_sha_stays_private_whole_and_gives_no_prefix() -> None:
    forms = private_forms(index())
    assert PLANTED in forms
    assert not [f for f in forms if PLANTED.startswith(f) and f != PLANTED]
    assert Matcher(forms).find("The fix lands with planted symlinks refused.") == set()
    assert Matcher(forms).find(f"It merged as {PLANTED}.") == {PLANTED}


def test_a_hex_sha_still_gives_its_prefixes() -> None:
    forms = set(private_forms(index()))
    assert {PRIVATE_SHA, PRIVATE_SHA[:8], PRIVATE_SHA[:9]} <= forms
    assert PRIVATE_SHA[:7] not in forms  # also the prefix of a crew commit's sha
    assert Matcher(sorted(forms)).find(f"Commit {PRIVATE_SHA[:8]} fixed it.") == {PRIVATE_SHA[:8]}


def test_the_checker_reads_the_rule_the_same_way(tmp_path: Path) -> None:
    world = checker_world(tmp_path)
    assert sorted(world.private) == sorted(PRIVATE)
    assert world.private_forms == private_forms(index())
    assert PLANTED in world.private_forms
    assert "planted" not in world.private_forms
    normal = check_v2.normal("The fix lands with planted symlinks refused.")
    assert not any(check_v2.appears(f, normal) for f in world.private_forms)
