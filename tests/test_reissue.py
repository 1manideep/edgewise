"""Re-issuing a grant revokes the token it replaces.

A grant lives in one file per agent and scope, so issuing again for the same pair writes over the file. The
token the file held would stay live with nothing left to list it: any copy of the old file (an agent's,
a link's) would keep working, and ``grant list`` would show only the new token. So the token a grant file
held is revoked when a new grant replaces it, durably and under the revocation store's lock, and the CLI
says which token it revoked. Only that grant is revoked: a file that does not verify, or that holds another
agent's or scope's grant, names no token this re-issue replaces.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest
from typer.testing import CliRunner

from edgewise import Edgewise, EdgewiseDenied, Grant, Home, grant_for_store, issue_grant
from edgewise.cli import app as cli
from edgewise.grants import grant_status, list_grants, save_grant
from edgewise.scope import Scope
from tests.conftest import SCOPES

NO_PEOPLE = SCOPES / "no-people.toml"


def _issue(home: Home, store: Path, scope: Path = NO_PEOPLE, agent: str = "scout") -> Grant:
    return grant_for_store(home, store, agent=agent, scope_path=scope, ttl_seconds=3600)


def _revoked(home: Home) -> set[str]:
    return set(json.loads(home.revoked_path.read_text())["tokens"]) if home.revoked_path.exists() else set()


def test_reissuing_a_grant_revokes_the_token_it_replaces(store_path: Path, home: Home) -> None:
    old = _issue(home, store_path)
    kept = home.root.parent / "scout-copy.token"  # a copy of the old file, as an agent or a link holds it
    kept.write_text(home.grant_path("scout", "no-people").read_text())

    new = _issue(home, store_path)

    assert new.token_id != old.token_id
    assert grant_status(home, old) == "revoked"
    assert grant_status(home, new) == "active"
    assert _revoked(home) == {old.token_id}
    assert [g.token_id for g in list_grants(home)] == [new.token_id]
    with (
        Edgewise.open(store_path, grant=kept, home=home) as ew,
        pytest.raises(EdgewiseDenied, match="revoked"),
    ):
        ew.find("export", k=1)
    with Edgewise.open(store_path, grant=home.grant_path("scout", "no-people"), home=home) as ew:
        assert ew.find("export", k=1).nodes


def test_grant_issue_says_which_token_it_revoked(store_path: Path, home: Home) -> None:
    args = ["grant", "issue", "--agent", "scout", "--scope", str(NO_PEOPLE), "--store", str(store_path)]
    first = CliRunner().invoke(cli, [*args, "--home", str(home.root)])
    assert first.exit_code == 0, first.output
    assert "revoked" not in first.output
    old = Grant.load(home.grant_path("scout", "no-people")).token_id

    again = CliRunner().invoke(cli, [*args, "--home", str(home.root)])

    assert again.exit_code == 0, again.output
    assert f"revoked {old}  (the token this grant replaces)" in again.output.splitlines()
    assert _revoked(home) == {old}


def test_client_add_again_says_which_token_it_revoked(store_path: Path, home: Home) -> None:
    args = ["client", "add", "scout", "--display", "Scout", "--scope", str(NO_PEOPLE)]
    args += ["--store", str(store_path)]
    assert CliRunner().invoke(cli, [*args, "--home", str(home.root)]).exit_code == 0
    old = Grant.load(home.grant_path("scout", "no-people")).token_id
    again = CliRunner().invoke(cli, [*args, "--home", str(home.root)])
    assert again.exit_code == 0, again.output
    assert f"revoked {old}  (the token this grant replaces)" in again.output.splitlines()


def test_only_the_grant_the_file_held_for_its_agent_and_scope_is_revoked(
    store_path: Path, home: Home
) -> None:
    """A dead grant needs no revoking; a file that does not verify, or that holds another agent's grant,
    names no token this re-issue replaces (revoking it would let a planted file take a live grant down)."""
    path = home.grant_path("scout", "no-people")
    expired = grant_for_store(home, store_path, agent="scout", scope_path=NO_PEOPLE, ttl_seconds=0.001)
    assert grant_status(home, expired, now=expired.expires_at) == "expired"
    _issue(home, store_path)
    assert _revoked(home) == set()

    other = _issue(home, store_path, agent="owner-bot")  # live, and copied over scout's file
    path.write_text(home.grant_path("owner-bot", "no-people").read_text())
    _issue(home, store_path)
    assert grant_status(home, other) == "active"

    body = json.loads(path.read_text())  # scout's live grant, made not to verify
    body["fingerprint"] = "0" * 16
    live = Grant.load(path)
    path.write_text(json.dumps(body))
    _issue(home, store_path)
    assert _revoked(home) == set()
    assert grant_status(home, live) == "active"  # its own file is gone; the owner revokes it by id


def test_reissues_at_once_leave_one_live_token(store_path: Path, home: Home) -> None:
    """Each re-issue reads the old file, revokes its token and writes the new one under one lock, so
    eight at once leave exactly one token live, the one the file holds."""
    first = _issue(home, store_path)
    scope = Scope.load(NO_PEOPLE)
    text = NO_PEOPLE.read_text()
    issued = [
        issue_grant(
            home, store_id=first.store_id, agent="scout", scope=scope, scope_toml=text, ttl_seconds=3600
        )
        for _ in range(8)
    ]
    start = threading.Barrier(len(issued))

    def save(grant: Grant) -> None:
        start.wait()
        save_grant(home, grant)

    threads = [threading.Thread(target=save, args=(g,)) for g in issued]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    live = [g for g in (first, *issued) if grant_status(home, g) == "active"]
    assert [g.token_id for g in live] == [Grant.load(home.grant_path("scout", "no-people")).token_id]
