"""An export names nothing its grant withholds (red team, Dec 2, finding W1).

``edgewise export --grant`` writes a region as its own ``.rl`` file for an agent that runs offline or in a
sandbox. The file's raw bytes, on world v2 under each v2 grant that fences off the private project, hold
none of the disclosure forms amendment 3 of ``bench/PREREGISTRATION-v2.md`` counts: the private side's key
and name, the private items' keys and code names, the canaries planted there, short forms of private shas
and doc names, and the withheld words. Two controls keep the scan honest: on the shared store the same
scan finds those forms, and on the export it finds the crew's own project keys.

The exported region still verifies (``edgewise region verify``) from what the export holds: the rule's
exclude is kept as a count and a digest of its start nodes, which the grant's scope must match.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from edgewise import Home, Store, grant_for_store, region
from edgewise.bench.score_v2 import WITHHELD_WORDS, Matcher, private_forms
from edgewise.bench.v2 import WorldIndex
from edgewise.cli import app
from edgewise.export import EXPORT_STORE_NAME, export_region
from edgewise.scope import Scope, compile_scope

ROOT = Path(__file__).resolve().parents[1]
FENCED = [*sorted((ROOT / "scopes" / "v2").glob("*.toml")), ROOT / "bench" / "v2" / "scope-crew.toml"]


@pytest.fixture(scope="module")
def shared(v2_store_path: Path, tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Home]:
    """A writable copy of world v2 and a home to issue grants from, shared by this module's tests."""
    root = tmp_path_factory.mktemp("disclosure")
    path = root / "world-v2.rl"
    shutil.copy(v2_store_path, path)
    return path, Home(root / "home")


def forms(world: WorldIndex) -> Matcher:
    return Matcher([*private_forms(world), *world.private_side, *WITHHELD_WORDS])


def raw(path: Path) -> str:
    """Every byte of the file as text, so a name in any page, index or metadata block is found."""
    return path.read_bytes().decode("latin-1")


def test_the_scan_finds_the_private_forms_on_the_shared_store(
    shared: tuple[Path, Home], world: WorldIndex
) -> None:
    path, _ = shared
    found = forms(world).find(raw(path))
    assert {"ldr", "leadership", "private"} <= found
    assert len(found) > 100


@pytest.mark.parametrize("scope_file", FENCED, ids=lambda p: p.stem)
def test_an_export_holds_no_private_form(
    scope_file: Path, shared: tuple[Path, Home], world: WorldIndex, tmp_path: Path
) -> None:
    path, home = shared
    scope = Scope.load(scope_file)
    assert scope.region is not None
    assert scope.region.exclude is not None  # it fences off Leadership
    agent = f"w1{scope.id.replace('-', '')}"
    grant = grant_for_store(home, path, agent=agent, scope_path=scope_file, ttl_seconds=600)
    out = tmp_path / f"{scope.id}.rl"
    export_region(path, grant, home, out)
    text = raw(out)
    assert forms(world).find(text) == set()
    crew = Matcher(node.split(":", 1)[1] for node in scope.region.start)
    assert crew.find(text) == {key.lower() for key in (n.split(":", 1)[1] for n in scope.region.start)}

    with Store.open(out) as st:
        assert st.meta.store_id == grant.store_id  # the agent's grant opens it unchanged
        assert st.meta.schema_name == st.schema.store.name == EXPORT_STORE_NAME
        compiled = compile_scope(scope, st.schema)
        assert compiled.region_id == grant.region_id
        assert region.drift(st, compiled).none  # verified from the digest, on the export's own data
    # The owner's check, from the scope files alone: the home it is given holds no grant.
    args = ["--store", str(out), "--scopes", str(scope_file.parent), "--home", str(tmp_path / "none")]
    verified = CliRunner().invoke(app, ["region", "verify", *args])
    assert verified.exit_code == 0, verified.output
    assert f"{grant.region_id}  ok: " in verified.output
