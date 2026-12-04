"""A grant ``edgewise ratchet`` narrowed meets every check a grant file meets (red team, Dec 2).

``verify_grant`` (finding 2) makes the gate's own checks before any field of a grant file is read. A
narrowed grant's root token wants the scope, digest and region it was issued for, and each narrowing the
digest of the scope it narrowed to, so the check builds the gate's call with ``Grant.call_args`` and checks
the narrowings the file records against what its token pins. Before it did, every narrowed grant read as
invalid: export, links, ``grant list`` and the re-issue below all turned it away.

Re-issuing a grant (finding 7) revokes the token its file held. After a narrowing that is the narrowed
token, and the revoke goes through the revocation store's one writer, which keeps the superseded list: a
writer that dropped it would bring the wider token the narrowing replaced back to life.

World v2 at seed 7 with the crew grant of test_ledger_safety.py; Dex looked at one ops ticket, so the
ratchet narrows his grant to the ops project.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest
from starlette.testclient import TestClient
from typer.testing import CliRunner

from edgewise import Edgewise, EdgewiseDenied, Home, grant_for_store, ratchet, region
from edgewise.cli import app as cli
from edgewise.export import ExportError, export_region
from edgewise.grants import (
    Binding,
    Grant,
    GrantError,
    grant_status,
    scan_grants,
    scope_digest,
    verify_grant,
)
from edgewise.mcp_server import Links, http_app
from edgewise.scope import RegionSpec, compile_scope
from edgewise.store import Store
from edgewise.ui_api import build_app
from tests.conftest import grant_file
from tests.test_ledger_safety import BLOCKER, World, build_crew_world, crew_walks
from tests.test_mcp import Rpc

runner = CliRunner()


@pytest.fixture(scope="module")
def v2(tmp_path_factory: pytest.TempPathFactory) -> World:
    return build_crew_world(tmp_path_factory.mktemp("narrowed-checks"))


@pytest.fixture
def narrowed(v2: World, tmp_path: Path) -> tuple[Home, Grant, Grant, Path]:
    """A home where the crew asked their questions and the owner ran ``edgewise ratchet --yes`` on Dex:
    the home, the grant the narrowing replaced, the narrowed grant, and a copy of the replaced file."""
    home = Home(tmp_path / "home")
    crew_walks(v2, home)
    path = grant_file(home, "dex", "crew")
    kept = shutil.copy(path, tmp_path / "dex-before.token")
    old = Grant.load(path)
    run = runner.invoke(
        cli, ["ratchet", "--agent", "dex", "--store", str(v2.store), "--home", str(home.root), "--yes"]
    )
    assert run.exit_code == 0, run.output
    new = Grant.load(path)
    assert new.narrowed_from == (old.binding,)
    assert new.scope().region == RegionSpec(start=("Project:OPS",), depth=2)
    return home, old, new, Path(kept)


def _export(v2: World, home: Home, grant: str, out: Path) -> tuple[int, str]:
    args = ["export", "region", str(out), "--grant", grant, "--store", str(v2.store)]
    run = runner.invoke(cli, [*args, "--home", str(home.root)])
    return run.exit_code, run.output


def test_a_narrowed_grant_passes_every_check_a_grant_file_meets(
    v2: World, narrowed: tuple[Home, Grant, Grant, Path], tmp_path: Path
) -> None:
    home, old, new, kept = narrowed
    path = grant_file(home, "dex", "crew")

    # The check every path makes, and the status the CLI and the UI show.
    verify_grant(home, new)
    assert (grant_status(home, old), grant_status(home, new)) == ("revoked", "active")
    good, bad = scan_grants(home)
    assert new.token_id in {g.token_id for g in good}
    assert bad == []
    listed = runner.invoke(cli, ["grant", "list", "--home", str(home.root)])
    assert "dex  crew  active  expires " in listed.output
    assert "invalid grant:" not in listed.output

    # Export, from the file and by the agent's name: the narrowed region, nothing more.
    with Store.open(v2.store, read_only=True) as st:
        members = set(region.open_region(st, compile_scope(new.scope(), st.schema))[1])
        assert members < set(region.open_region(st, compile_scope(old.scope(), st.schema))[1])
    done = export_region(v2.store, new, home, tmp_path / "api.rl")
    assert sum(done.nodes.values()) == len(members)
    for n, how in enumerate((str(path), "dex")):
        code, out = _export(v2, home, how, tmp_path / f"cli-{n}.rl")
        assert code == 0, out
        assert f"of dex's grant, {len(members)} nodes" in out
    with Store.open(done.path) as st:
        assert st.meta.store_id == new.store_id
        assert region.drift(st, compile_scope(new.scope(), st.schema)).none
    # The grant it replaced is refused, as itself and by its file.
    with pytest.raises(ExportError, match="is revoked"):
        export_region(v2.store, old, home, tmp_path / "old.rl")
    code, out = _export(v2, home, str(kept), tmp_path / "old.rl")
    assert code == 1
    assert "is revoked" in out

    # A link to it, the link's view, and its MCP tools.
    secret = Links(home).add(path)
    ui = build_app(v2.store, home, scope_dir=None, bench_dir=None)
    with TestClient(ui, base_url="http://127.0.0.1") as c:
        graph = c.get(f"/v/{secret}/api/graph")
    assert graph.status_code == 200
    assert BLOCKER in graph.text
    with TestClient(http_app(v2.store, home), base_url="http://127.0.0.1:7480") as c:
        found = Rpc(c, f"/mcp/{secret}").tool("find", text="staging rolls back")
    assert not found["isError"], found


# Each is a grant file someone edited, with no key: the narrowed grant made to read as something its
# token was not signed for.
def _left_out(old: Grant, new: Grant) -> Grant:
    """The narrowing left out of the file."""
    return replace(new, narrowed_from=())


def _replaced_token(old: Grant, new: Grant) -> Grant:
    """The token the narrowing replaced, under the narrowed file: the root wants nothing more, so the
    call the gate builds passes it, and only the narrowings it does not pin give it away."""
    return replace(new, token=old.token)


def _wider_root(old: Grant, new: Grant) -> Grant:
    """The scope it was issued for, recorded wider."""
    issued = old.scope()
    assert issued.region is not None
    wide = issued.model_copy(update={"region": issued.region.model_copy(update={"depth": 3})})
    text = ratchet.scope_toml(wide)
    return replace(new, narrowed_from=(Binding(wide.id, scope_digest(wide), wide.region_id, text),))


def _swapped(old: Grant, new: Grant) -> Grant:
    """Another narrower scope in force than the one the token pins."""
    other = new.scope().model_copy(update={"region": RegionSpec(start=("Project:HLP",), depth=2)})
    return replace(
        new, scope_toml=ratchet.scope_toml(other), scope_digest=scope_digest(other), region_id=other.region_id
    )


TAMPERED: dict[str, Callable[[Grant, Grant], Grant]] = {
    "narrowing left out": _left_out,
    "replaced token": _replaced_token,
    "wider root": _wider_root,
    "swapped scope": _swapped,
}


@pytest.mark.parametrize("tamper", TAMPERED.values(), ids=TAMPERED.keys())
def test_a_narrowed_grant_with_a_tampered_narrowing_is_refused(
    v2: World,
    narrowed: tuple[Home, Grant, Grant, Path],
    tmp_path: Path,
    tamper: Callable[[Grant, Grant], Grant],
) -> None:
    home, old, new, _ = narrowed
    bad = tamper(old, new)
    assert bad != new

    with pytest.raises(GrantError, match="does not verify"):
        verify_grant(home, bad)
    assert grant_status(home, bad) == "invalid"
    out = tmp_path / "region.rl"
    with pytest.raises(ExportError, match="does not verify"):
        export_region(v2.store, bad, home, out)
    assert not out.exists()

    # As a file: refused when it is read, or when it is checked, by every path that takes one.
    path = tmp_path / "tampered.token"
    path.write_text(bad.to_json())
    code, said = _export(v2, home, str(path), out)
    assert code == 1
    assert "does not verify" in said or "do not match its token" in said
    assert not out.exists()
    with pytest.raises(GrantError):
        Links(home).add(path)
    with pytest.raises((GrantError, EdgewiseDenied)), Edgewise.open(v2.store, grant=path, home=home) as ew:
        ew.find("staging", k=1)
    # The genuine file beside it still works.
    verify_grant(home, Grant.load(grant_file(home, "dex", "crew")))


def test_reissuing_a_narrowed_grant_revokes_it_and_keeps_the_superseded_list(
    v2: World, narrowed: tuple[Home, Grant, Grant, Path]
) -> None:
    home, old, new, kept = narrowed
    held = json.loads(home.revoked_path.read_text())
    assert held.get("superseded") == [old.token_id]

    again = grant_for_store(home, v2.store, agent="dex", scope_path=v2.crew_scope, ttl_seconds=600)

    after = json.loads(home.revoked_path.read_text())
    assert after["superseded"] == [old.token_id]  # the narrowing still holds
    assert new.token_id in after["tokens"]  # the narrowed token the file held is revoked
    assert set(after["tokens"]) - set(held["tokens"]) == {new.token_id}
    statuses = [grant_status(home, g) for g in (old, new, again)]
    assert statuses == ["revoked", "revoked", "active"]
    # The wider token the narrowing replaced stays refused by the gate itself, from a copy of its file.
    with Edgewise.open(v2.store, grant=kept, home=home) as ew, pytest.raises(EdgewiseDenied) as denied:
        ew.find("staging", k=1)
    assert denied.value.reason == "REVOKED"
    with Edgewise.open(v2.store, grant=grant_file(home, "dex", "crew"), home=home) as ew:
        assert ew.find("staging", k=1).nodes

    # Through the CLI as well: it names the token it revoked, and the list is still intact.
    args = ["grant", "issue", "--agent", "dex", "--scope", str(v2.crew_scope), "--store", str(v2.store)]
    run = runner.invoke(cli, [*args, "--home", str(home.root)])
    assert run.exit_code == 0, run.output
    assert f"revoked {again.token_id}  (the token this grant replaces)" in run.output.splitlines()
    assert json.loads(home.revoked_path.read_text())["superseded"] == [old.token_id]
