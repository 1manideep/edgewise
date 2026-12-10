"""A forged grant file is refused on every path that takes one, before any field of it is trusted.

The forgery the red team made: take a narrow grant, paste the open scope's text, id, digest and region
into the file and into the token's own caveats, and zero the signature. The walker always refused it
(its gate checks the signature on every call), but ``export`` read only revocation and expiry and wrote
the open region out. Every path now runs the gate's own checks on the file first: the signature under
this home's store key, the binding to the agent this home holds, and the file's store, scope, digest and
region against the signed caveats.
"""

from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any

import pytest
from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st
from starlette.testclient import TestClient
from typer.testing import CliRunner

from edgewise import Edgewise, Home, grant_for_store
from edgewise.cli import app as cli
from edgewise.demo.seed import ensure_grants
from edgewise.export import ExportError, export_region
from edgewise.grants import (
    Grant,
    GrantError,
    grant_status,
    list_grants,
    scan_grants,
    scope_digest,
    verify_grant,
)
from edgewise.mcp_server import Links, http_app, serve_stdio
from edgewise.scope import Scope
from edgewise.shares import reader_regions
from edgewise.store import Store
from edgewise.ui_api import build_app
from edgewise.walker import EdgewiseError
from tests.conftest import SCOPES, grant_file
from tests.test_mcp import Rpc

OPEN_TEXT = (SCOPES / "open.toml").read_text()
OPEN = Scope.from_toml(OPEN_TEXT)
# What a forger can change in a grant file without any key: every one of these alone must be refused.
PARTS = ("signature", "scope text", "scope id", "digest", "region", "token caveats", "agent", "store")
# The red team's forgery: the narrow grant made to read as the open one, with no key.
RED_TEAM = frozenset({"signature", "scope text", "scope id", "digest", "region", "token caveats"})


def _decode(token: str) -> dict[str, Any]:
    raw = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4))
    return json.loads(raw)  # type: ignore[no-any-return]


def _encode(payload: dict[str, Any]) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def forge(genuine: Path, parts: frozenset[str], signature: str, out: Path) -> Path:
    """A copy of the grant file at ``genuine`` with ``parts`` changed to the open scope's (or, for the
    signature, to ``signature``), as someone with the file and no key could."""
    body = json.loads(genuine.read_text())
    token = _decode(body["token"])
    if "signature" in parts:
        token["signature"] = signature
    if "token caveats" in parts:
        swap = {"scope": OPEN.id, "scope_digest": scope_digest(OPEN), "region": OPEN.region_id}
        for hop in token["caveats_by_hop"]:
            for caveat in hop:
                key = caveat["params"].get("key")
                if caveat["kind"] == "arg_constraint" and key in swap:
                    caveat["params"]["equals"] = swap[key]
    body["token"] = _encode(token)
    if "scope text" in parts:
        body["scope"] = OPEN_TEXT
    if "scope id" in parts:
        body["scope_id"] = OPEN.id
    if "digest" in parts:
        body["scope_digest"] = scope_digest(OPEN)
    if "region" in parts:
        body["region"] = OPEN.region_id
    if "agent" in parts:
        body["agent"] = "owner-bot"  # another agent this home holds
    if "store" in parts:
        body["store_id"] = "another-store"
    out.write_text(json.dumps(body, indent=2))
    return out


@pytest.fixture(scope="module")
def home_and_grant(store_path: Path, tmp_path_factory: pytest.TempPathFactory) -> tuple[Home, Path]:
    """A home with a narrow grant (no people) for contractor, and an open one for another agent."""
    home = Home(tmp_path_factory.mktemp("forged") / "home")
    grant_for_store(
        home, store_path, agent="contractor", scope_path=SCOPES / "no-people.toml", ttl_seconds=3600
    )
    grant_for_store(home, store_path, agent="owner-bot", scope_path=SCOPES / "open.toml", ttl_seconds=3600)
    return home, grant_file(home, "contractor", "no-people")


def test_the_genuine_grant_verifies(home_and_grant: tuple[Home, Path]) -> None:
    home, genuine = home_and_grant
    grant = Grant.load(genuine)
    verify_grant(home, grant)
    assert grant_status(home, grant) == "active"


ZERO = "0" * 64
SIGNATURES = st.one_of(st.just(ZERO), st.text(alphabet="0123456789abcdef", min_size=64, max_size=64))


@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(parts=st.frozensets(st.sampled_from(PARTS), min_size=1), signature=SIGNATURES)
@example(parts=RED_TEAM, signature=ZERO)
def test_export_refuses_any_forged_grant_file(
    home_and_grant: tuple[Home, Path],
    store_path: Path,
    tmp_path: Path,
    parts: frozenset[str],
    signature: str,
) -> None:
    home, genuine = home_and_grant
    if "signature" in parts and _decode(json.loads(genuine.read_text())["token"])["signature"] == signature:
        parts = parts - {"signature"} or frozenset({"region"})
    forged = forge(genuine, parts, signature, tmp_path / "forged.token")
    out = tmp_path / "region.rl"
    args = ["export", "region", str(out), "--grant", str(forged), "--store", str(store_path)]
    result = CliRunner().invoke(cli, [*args, "--home", str(home.root)])
    assert result.exit_code == 1, (sorted(parts), result.output)
    assert not out.exists()
    try:
        grant = Grant.load(forged)
    except GrantError:
        return  # refused before it is a grant at all
    with pytest.raises((GrantError, ExportError)):
        export_region(store_path, grant, home, out)
    assert not out.exists()


FORGERIES = [RED_TEAM, *(frozenset({p}) for p in PARTS)]


def _find_once(store: Path, grant: Path, home: Home) -> None:
    ew = Edgewise.open(store, grant=grant, home=home)
    try:
        ew.find("Kofi")
    finally:
        ew.close()


@pytest.mark.parametrize("parts", FORGERIES, ids=lambda p: "+".join(sorted(p)))
def test_every_path_that_takes_a_grant_file_refuses_a_forged_one(
    home_and_grant: tuple[Home, Path], store_path: Path, tmp_path: Path, parts: frozenset[str]
) -> None:
    home, genuine = home_and_grant
    forged = forge(genuine, parts, ZERO, tmp_path / "forged.token")
    try:
        grant = Grant.load(forged)
    except GrantError:
        pytest.skip("not a grant file at all, so nothing can take it")

    # The check every path makes, and the status the CLI and the UI show.
    with pytest.raises(GrantError):
        verify_grant(home, grant)
    assert grant_status(home, grant) == "invalid"

    # edgewise link add, and the relay's link add: no link is made for it.
    with pytest.raises(GrantError):
        Links(home).add(forged)
    linked = CliRunner().invoke(cli, ["link", "add", "--grant", str(forged), "--home", str(home.root)])
    assert (linked.exit_code, "does not verify" in linked.output) == (1, True)
    assert Links(home).list() == []

    # edgewise serve --grant (stdio) refuses before it serves.
    with pytest.raises(GrantError):
        serve_stdio(store_path, forged, home)
    served = CliRunner().invoke(
        cli, ["serve", "--store", str(store_path), "--grant", str(forged), "--home", str(home.root)]
    )
    assert served.exit_code == 1
    assert "does not verify" in served.output

    # The walker: it refuses the file when it opens it, or its gate refuses the first call (this held).
    with pytest.raises((GrantError, EdgewiseError)):
        _find_once(store_path, forged, home)

    # A file in the home's own grants folder: not listed, not a reader, not a demo grant to reuse.
    planted = home.grant_path("contractor", "open", grant.store_id)
    planted.write_text(forged.read_text())
    try:
        assert grant not in list_grants(home)  # the genuine grant, with the same token id, still is
        bad = [b for b in scan_grants(home)[1] if b.path == planted]
        assert len(bad) == 1
        assert "does not verify" in bad[0].reason
        with Store.open(store_path, read_only=True) as st_:
            assert OPEN.region_id not in reader_regions(home, st_, "contractor")
        listed = CliRunner().invoke(cli, ["grant", "list", "--home", str(home.root)])
        assert "invalid grant:" in listed.output
    finally:
        planted.unlink()


def test_a_link_whose_file_is_swapped_for_a_forgery_is_closed(
    home_and_grant: tuple[Home, Path], store_path: Path, tmp_path: Path
) -> None:
    """A link stores the path of its grant file. A forgery written over that file afterwards opens neither
    the link's view nor its MCP tools."""
    home, genuine = home_and_grant
    own = Home(tmp_path / "home")
    for name in ("agents", "secrets"):
        (own.root / name).mkdir(parents=True)
        for f in (home.root / name).iterdir():
            (own.root / name / f.name).write_bytes(f.read_bytes())
    path = tmp_path / "contractor.token"
    path.write_text(genuine.read_text())
    secret = Links(own).add(path)
    forge(genuine, RED_TEAM, ZERO, path)
    ui = build_app(store_path, own, scope_dir=SCOPES, bench_dir=None)
    with TestClient(ui, base_url="http://127.0.0.1") as c:
        assert c.get(f"/v/{secret}/api/graph").status_code == 404
    with TestClient(http_app(store_path, own), base_url="http://127.0.0.1:7480") as c:
        out = Rpc(c, f"/mcp/{secret}").tool("find", text="Kofi")
        assert out["isError"]


def test_the_demo_issues_a_new_grant_over_a_forged_one(store_path: Path, tmp_path: Path) -> None:
    home = Home(tmp_path / "home")
    first = ensure_grants(home, store_path, SCOPES)
    agent, grant = next(iter(first.items()))
    path = home.grant_path(agent, grant.scope_id, grant.store_id)
    forge(path, frozenset({"signature"}), ZERO, path)
    again = ensure_grants(home, store_path, SCOPES)
    assert again[agent].token_id != grant.token_id or Grant.load(path).token.signature != ZERO
    verify_grant(home, Grant.load(path))
