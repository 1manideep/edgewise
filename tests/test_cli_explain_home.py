"""The owner's explanations read the owner's withdrawn list, as the UI does: ``who-can-see`` and ``why-not``
say a withdrawn note is seen by no region and kept from every reader, not that a region keeps it."""

from __future__ import annotations

from pathlib import Path

from typer.testing import CliRunner

from edgewise.cli import app
from tests.test_visible_members import WITHDRAWN, World, make_world

KEPT = "Ticket:ATL-2"  # a member that is not withdrawn: the control


def _run(*args: str, code: int = 0) -> str:
    out = CliRunner().invoke(app, list(args))
    assert out.exit_code == code, out.output
    return out.output


def _ask(world: World, node: str) -> tuple[str, str]:
    scopes, store, home = str(world.scope_path.parent), str(world.store), str(world.home.root)
    seen = _run("who-can-see", node, "--store", store, "--scopes", scopes, "--home", home)
    why = _run("why-not", node, "--agent", "agent", "--store", store, "--home", home)
    return seen, why


def test_a_withdrawn_note_is_seen_by_no_region_and_kept_from_every_reader(tmp_path: Path) -> None:
    world = make_world(tmp_path, withdrawn=False)
    store = str(world.store)
    _run("region", "add", "--store", store, "--all", str(world.scope_path.parent))

    seen, why = _ask(world, WITHDRAWN)  # before: the control, a note nobody has withdrawn is seen
    assert "(grants: agent (active))" in seen  # the region the agent holds sees it
    assert f"{WITHDRAWN} is seen by 0 regions." not in seen
    assert "sync withdrew it" not in why

    world.withdraw([WITHDRAWN])
    seen, why = _ask(world, WITHDRAWN)
    assert seen == f"{WITHDRAWN} is seen by 0 regions.\n"
    assert "kept from every reader" in why
    assert "the sync withdrew it" in why

    seen, why = _ask(world, KEPT)  # the withdrawn list names one note, not the region
    assert "(grants: agent (active))" in seen
    assert f"{KEPT} is seen by 0 regions." not in seen
    assert "sync withdrew it" not in why
