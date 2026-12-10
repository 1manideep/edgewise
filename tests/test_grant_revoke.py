"""``edgewise grant revoke`` revokes a token this home knows, and fails clearly on any other id.

A typo used to print "revoked" and exit 0, so an owner who mistyped an id believed a grant was stopped while
it kept working. A token is known when a grant file the home holds carries it (in its own folder, or one a
link opens, in the token's chain), or when the audit log has seen it (a grant issued and handed out with no
file kept). Anything else fails with exit 1 and revokes nothing.
"""

from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

from edgewise import Edgewise, Home, attenuate_grant, grant_for_store
from edgewise.cli import app as cli
from edgewise.grants import grant_status
from edgewise.mcp_server import Links
from tests.conftest import SCOPES, grant_file

NO_PEOPLE = SCOPES / "no-people.toml"


def _revoke(home: Home, token_id: str) -> tuple[int, str]:
    out = CliRunner().invoke(cli, ["grant", "revoke", token_id, "--home", str(home.root)])
    return out.exit_code, out.output


def test_an_unknown_token_id_fails_and_revokes_nothing(store_path: Path, home: Home) -> None:
    grant = grant_for_store(home, store_path, agent="contractor", scope_path=NO_PEOPLE, ttl_seconds=3600)
    for bad in ("not-a-real-id", "0" * 32, grant.token_id[:8], grant.token_id.upper(), f" {grant.token_id}"):
        code, output = _revoke(home, bad)
        assert code == 1, (bad, output)
        assert "nothing was revoked" in output, (bad, output)
        assert "edgewise grant list" in output
    assert not home.revoked_path.exists()
    assert grant_status(home, grant) == "active"


def test_a_known_token_is_revoked_once_and_says_so(store_path: Path, home: Home) -> None:
    grant = grant_for_store(home, store_path, agent="contractor", scope_path=NO_PEOPLE, ttl_seconds=3600)
    assert _revoke(home, grant.token_id) == (0, f"revoked {grant.token_id}\n")
    assert grant_status(home, grant) == "revoked"
    assert _revoke(home, grant.token_id) == (0, f"{grant.token_id} was already revoked\n")
    assert json.loads(home.revoked_path.read_text())["tokens"] == [grant.token_id]


def test_tokens_known_from_links_chains_and_the_audit_log_can_be_revoked(
    store_path: Path, home: Home, tmp_path: Path
) -> None:
    # A narrowed grant kept outside the grants folder and opened by a link; its parent is in its chain.
    parent = grant_for_store(home, store_path, agent="contractor", scope_path=NO_PEOPLE, ttl_seconds=3600)
    narrowed = attenuate_grant(home, parent, ttl_seconds=600)
    elsewhere = narrowed.save(tmp_path / "narrowed.token")
    Links(home).add(elsewhere)
    (grant_file(home, "contractor", "no-people")).unlink()  # the parent's own file is gone
    # A grant handed out with no file kept: only the audit log has seen its token.
    unsaved = grant_for_store(
        home, store_path, agent="courier", scope_path=SCOPES / "open.toml", ttl_seconds=3600, save=False
    )
    with Edgewise.open(store_path, grant=unsaved, home=home) as ew:
        ew.find("export", k=1)

    for token_id in (narrowed.token_id, parent.token_id, unsaved.token_id):
        assert _revoke(home, token_id) == (0, f"revoked {token_id}\n")
    assert grant_status(home, unsaved) == "revoked"
