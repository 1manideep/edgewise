"""Security tests for grants (DESIGN.md section 16)."""

from __future__ import annotations

import json
import stat
import time
from dataclasses import replace
from pathlib import Path

import pytest
from ratchet_core import Ed25519WorkloadIdentity

from edgewise import (
    Edgewise,
    EdgewiseDenied,
    EdgewiseError,
    Grant,
    GrantError,
    Home,
    Scope,
    attenuate_grant,
    grant_for_store,
    issue_grant,
    load_agent,
    new_agent,
    read_receipts,
    revoke,
)
from edgewise.grants import Gate, grant_status, list_agents, list_grants, scope_digest
from tests.conftest import SCOPES, build_store, grant_file


def _grant(
    home: Home, store: Path, scope: str = "no-people", agent: str = "tester", ttl: float = 3600
) -> Grant:
    return grant_for_store(home, store, agent=agent, scope_path=SCOPES / f"{scope}.toml", ttl_seconds=ttl)


def _first_call(ew: Edgewise) -> None:
    ew.find("export", k=1)


def test_a_valid_grant_works_and_is_audited(store_path: Path, home: Home) -> None:
    grant = _grant(home, store_path)
    with Edgewise.open(store_path, grant=grant_file(home, "tester", "no-people"), home=home) as ew:
        assert ew.scope.id == "no-people"
        _first_call(ew)
    kinds = [(r.tool, r.decision) for r in read_receipts(home.audit_path)]
    assert kinds == [("find", "ALLOW"), ("find", "RESULT")]
    assert grant_status(home, grant) == "active"


def test_agent_supplied_scope_is_ignored(store_path: Path, home: Home) -> None:
    grant = _grant(home, store_path, "no-people")
    gate = Gate(home, grant, load_agent(home, "tester"), grant.store_id)
    # The agent claims a wider scope; the gate replaces it with the grant's own before Ratchet sees it.
    decision = gate.authorize(
        "find", {"text": "x", "scope": "open", "scope_digest": "forged", "region": "open@forged"}
    )
    assert decision.allowed
    with Edgewise.open(store_path, grant=grant, home=home) as ew:
        s = ew.start("q")
        for node in ew.find("ana kofi", k=10, session=s).nodes:
            assert node.label != "Person"


def test_a_token_for_another_scope_is_denied(store_path: Path, home: Home) -> None:
    narrow = _grant(home, store_path, "no-people")
    wide = _grant(home, store_path, "open")
    open_text = (SCOPES / "open.toml").read_text()
    open_scope = Scope.from_toml(open_text)
    # Swap the scope in the grant file for the open one, digest and region and all: the file is
    # consistent, but the token still says no-people, so Ratchet refuses the first call.
    forged = replace(
        narrow,
        scope_id="open",
        scope_toml=open_text,
        scope_digest=scope_digest(open_scope),
        region_id=wide.region_id,
    )
    with Edgewise.open(store_path, grant=forged, home=home) as ew, pytest.raises(EdgewiseDenied) as e:
        ew.find("q")
    assert e.value.reason == "CAVEAT_NOT_SATISFIED"


def test_the_token_binds_the_region(store_path: Path, home: Home) -> None:
    grant = _grant(home, store_path, "no-people")
    assert grant.region_id.startswith("no-people@")
    assert json.loads(grant_file(home, "tester", "no-people").read_text())["region"] == grant.region_id
    # A grant file pointed at another region is refused by Ratchet, even past the walker's own check.
    moved = replace(grant, region_id="no-people@000000000000")
    gate = Gate(home, moved, load_agent(home, "tester"), grant.store_id)
    decision = gate.authorize("find", {"text": "x"})
    assert not decision.allowed
    assert decision.reason_code == "CAVEAT_NOT_SATISFIED"


def test_a_scope_swap_that_keeps_the_old_region_is_refused_at_open(store_path: Path, home: Home) -> None:
    narrow = _grant(home, store_path, "no-people")
    open_text = (SCOPES / "open.toml").read_text()
    forged = replace(
        narrow, scope_id="open", scope_toml=open_text, scope_digest=scope_digest(Scope.from_toml(open_text))
    )
    with pytest.raises(EdgewiseError, match="region in this grant file does not match its scope"):
        Edgewise.open(store_path, grant=forged, home=home)


def test_an_edited_scope_in_the_grant_file_is_refused(store_path: Path, home: Home) -> None:
    _grant(home, store_path, "no-people")
    path = grant_file(home, "tester", "no-people")
    body = json.loads(path.read_text())
    body["scope"] = body["scope"].replace('labels = ["Project"', 'labels = ["Person", "Project"')
    path.write_text(json.dumps(body))
    with pytest.raises(GrantError, match="changed after the grant was issued"):
        Edgewise.open(store_path, grant=path, home=home)


def test_a_grant_for_the_v1_tools_asks_for_a_new_one(store_path: Path, home: Home) -> None:
    _grant(home, store_path, "no-people")
    path = grant_file(home, "tester", "no-people")
    body = json.loads(path.read_text())
    path.write_text(json.dumps({**body, "version": 1}))
    with pytest.raises(GrantError, match="is a grant for the v1 tools; issue a new one"):
        Edgewise.open(store_path, grant=path, home=home)
    path.write_text(json.dumps({**body, "version": 99}))
    with pytest.raises(GrantError, match="from another version of Edgewise"):
        Edgewise.open(store_path, grant=path, home=home)


def test_a_token_for_another_store_is_denied(store_path: Path, home: Home, tmp_path: Path) -> None:
    other = build_store(tmp_path / "other.rl", store_id="other-store")
    grant = _grant(home, store_path)
    with pytest.raises(EdgewiseError, match="different store"):
        Edgewise.open(other, grant=grant, home=home)
    # Rewriting the grant's store id does not help: the token is signed for the first store.
    moved = replace(grant, store_id="other-store")
    with Edgewise.open(other, grant=moved, home=home) as ew, pytest.raises(EdgewiseDenied) as e:
        ew.find("q")
    assert e.value.reason == "INVALID_SIGNATURE"
    # Also once the other store has a secret of its own.
    _grant(home, other, agent="second")
    with Edgewise.open(other, grant=moved, home=home) as ew, pytest.raises(EdgewiseDenied) as e:
        ew.find("q")
    assert e.value.reason == "INVALID_SIGNATURE"


def test_an_expired_token_is_denied(store_path: Path, home: Home, monkeypatch: pytest.MonkeyPatch) -> None:
    grant = _grant(home, store_path, ttl=60)
    with Edgewise.open(store_path, grant=grant, home=home) as ew:
        s = ew.start("q")
        later = time.time() + 61
        monkeypatch.setattr(time, "time", lambda: later)
        with pytest.raises(EdgewiseDenied) as e:
            ew.find("export", session=s)
        assert e.value.reason == "EXPIRED"
        assert str(e.value) == "Not allowed (EXPIRED): this grant has expired."
        assert grant_status(home, grant) == "expired"


def test_a_revoked_token_is_denied_in_a_running_walker(store_path: Path, home: Home) -> None:
    grant = _grant(home, store_path)
    with Edgewise.open(store_path, grant=grant, home=home) as ew:
        s = ew.start("q")
        ew.find("export", k=1, session=s)
        revoke(home, grant.token_id)
        with pytest.raises(EdgewiseDenied) as e:
            ew.find("export", k=1, session=s)
        assert e.value.reason == "REVOKED"
    assert grant_status(home, grant) == "revoked"
    denials = [r for r in read_receipts(home.audit_path) if r.decision == "DENY"]
    assert [(r.tool, r.reason) for r in denials] == [("find", "REVOKED")]


def test_a_token_presented_by_another_agent_is_denied(store_path: Path, home: Home) -> None:
    grant = _grant(home, store_path)
    stranger = Ed25519WorkloadIdentity("tester")  # same name, different key
    with (
        Edgewise.open(store_path, grant=grant, home=home, identity=stranger) as ew,
        pytest.raises(EdgewiseDenied) as e,
    ):
        ew.find("q")
    assert e.value.reason == "NOT_BOUND"


def test_attenuation_only_narrows(store_path: Path, home: Home) -> None:
    grant = _grant(home, store_path, ttl=3600)
    shorter = attenuate_grant(home, grant, ttl_seconds=60)
    assert shorter.expires_at < grant.expires_at
    with pytest.raises(GrantError, match="only be narrowed"):
        attenuate_grant(home, shorter, ttl_seconds=7200)
    find_only = attenuate_grant(home, grant, tools=["find", "answer"])
    with Edgewise.open(store_path, grant=find_only, home=home) as ew:
        s = ew.start("q")
        node = ew.find("export", k=1, session=s).nodes[0]
        with pytest.raises(EdgewiseDenied) as e:
            ew.walk(node.id, session=s)
        assert e.value.reason == "CAVEAT_NOT_SATISFIED"
    for bad in ([], ["find", "delete"]):
        with pytest.raises(GrantError, match="Unknown or empty"):
            attenuate_grant(home, grant, tools=bad)
    with pytest.raises(GrantError, match="Say what to narrow"):
        attenuate_grant(home, grant)


def test_grant_files_and_keys_are_private(store_path: Path, home: Home) -> None:
    grant = _grant(home, store_path)
    for path in (
        home.agent_path("tester"),
        grant_file(home, "tester", "no-people"),
        home.secret_path(grant.store_id),
    ):
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE((home.root / "agents").stat().st_mode) == 0o700
    text = grant_file(home, "tester", "no-people").read_text()
    assert home.secret_path(grant.store_id).read_bytes().hex() not in text


def test_round_trips_and_listing(store_path: Path, home: Home) -> None:
    grant = _grant(home, store_path)
    loaded = Grant.load(grant_file(home, "tester", "no-people"))
    assert loaded.token == grant.token
    assert loaded.scope() == grant.scope()
    assert list_agents(home) == [("tester", load_agent(home, "tester").fingerprint)]
    assert [g.token_id for g in list_grants(home)] == [grant.token_id]


def test_bad_inputs(store_path: Path, home: Home, tmp_path: Path) -> None:
    with pytest.raises(GrantError, match="not valid"):
        new_agent(home, "Bad Name")
    with pytest.raises(GrantError, match="No agent named"):
        load_agent(home, "nobody")
    new_agent(home, "dup")
    with pytest.raises(GrantError, match="already exists"):
        new_agent(home, "dup")
    with pytest.raises(GrantError, match="No grant file"):
        Grant.load(tmp_path / "missing.token")
    (tmp_path / "junk.token").write_text("{not json")
    with pytest.raises(GrantError, match="not a valid grant file"):
        Grant.load(tmp_path / "junk.token")
    (tmp_path / "v9.token").write_text(json.dumps({"version": 9}))
    with pytest.raises(GrantError, match="from another version of Edgewise"):
        Grant.load(tmp_path / "v9.token")
    scope = Scope.from_toml((SCOPES / "open.toml").read_text())
    with pytest.raises(GrantError, match="must be positive"):
        issue_grant(home, store_id="s", agent="dup", scope=scope, scope_toml="", ttl_seconds=0)
    with pytest.raises(GrantError, match="does not match"):
        issue_grant(
            home,
            store_id="s",
            agent="dup",
            scope=scope,
            scope_toml='id = "x"\nlabels = ["Ticket"]\n',
            ttl_seconds=5,
        )
    with pytest.raises(GrantError, match="not valid"):
        home.secret_path("../escape")
    with pytest.raises(GrantError, match="No grant has been issued"):
        home.store_secret("never-issued")


def test_tampered_local_state_is_refused(store_path: Path, home: Home) -> None:
    grant = _grant(home, store_path)
    home.secret_path(grant.store_id).write_bytes(b"short")
    with pytest.raises(GrantError, match="32-byte secret"):
        home.store_secret(grant.store_id)
    body = json.loads(home.agent_path("tester").read_text())
    body["fingerprint"] = "0" * 16
    home.agent_path("tester").write_text(json.dumps(body))
    with pytest.raises(GrantError, match="fingerprint does not match"):
        load_agent(home, "tester")


def test_revoking_a_root_revokes_the_grant(store_path: Path, home: Home) -> None:
    from edgewise.grants import FileRevocationStore

    grant = _grant(home, store_path)
    FileRevocationStore(home.revoked_path).revoke_root(grant.token.root_id)
    assert grant_status(home, grant) == "revoked"


# Write grants (docs/specs/one-memory-many-ais.md sections 2.2 and 3.3) ---------------------------------

REMEMBER_ARGS = {"node": "Ticket:ATL-1", "chars": 40, "session": "7f3a2c19"}


def _tool_patterns(grant: Grant) -> list[str]:
    return [str(c.params["pattern"]) for c in grant.token.caveats if c.kind.value == "tool_name"]


def test_a_read_grant_keeps_todays_tool_caveat(store_path: Path, home: Home) -> None:
    grant = _grant(home, store_path)
    assert _tool_patterns(grant) == ["(find|walk|path|answer|why)"]
    assert grant.tools == ("find", "walk", "path", "answer", "why")
    assert not grant.can_write
    gate = Gate(home, grant, load_agent(home, "tester"), grant.store_id)
    assert gate.authorize("remember", REMEMBER_ARGS).reason_code == "CAVEAT_NOT_SATISFIED"
    denied = read_receipts(home.audit_path)[-1]
    assert (denied.tool, denied.decision, denied.reason) == ("remember", "DENY", "CAVEAT_NOT_SATISFIED")


def test_a_write_grant_adds_remember_and_nothing_else(store_path: Path, home: Home) -> None:
    grant = grant_for_store(
        home, store_path, agent="writer", scope_path=SCOPES / "no-people.toml", ttl_seconds=3600, write=True
    )
    assert _tool_patterns(grant) == ["(find|walk|path|answer|why|remember)"]
    assert grant.can_write
    loaded = Grant.load(grant_file(home, "writer", "no-people"))
    assert loaded.tools == grant.tools == ("find", "walk", "path", "answer", "why", "remember")
    gate = Gate(home, grant, load_agent(home, "writer"), grant.store_id)
    assert gate.authorize("remember", REMEMBER_ARGS).allowed
    assert gate.authorize("find", {"text": "export"}).allowed
    assert gate.authorize("forget", REMEMBER_ARGS).reason_code == "CAVEAT_NOT_SATISFIED"
    # The scope, digest and region still come from the grant: a write grant is the same region.
    read = _grant(home, store_path, agent="reader")
    assert (grant.scope_id, grant.scope_digest, grant.region_id) == (
        read.scope_id,
        read.scope_digest,
        read.region_id,
    )


def test_attenuation_can_drop_remember_and_nothing_adds_it(store_path: Path, home: Home) -> None:
    from ratchet_core import attenuate, tool_name_caveat

    writer = grant_for_store(
        home, store_path, agent="writer", scope_path=SCOPES / "no-people.toml", ttl_seconds=3600, write=True
    )
    dropped = attenuate_grant(home, writer, tools=["find", "walk", "path", "answer", "why"])
    assert not dropped.can_write
    gate = Gate(home, dropped, load_agent(home, "writer"), dropped.store_id)
    assert gate.authorize("remember", REMEMBER_ARGS).reason_code == "CAVEAT_NOT_SATISFIED"
    assert gate.authorize("walk", {"node": "Ticket:ATL-1"}).allowed
    # A read grant cannot be narrowed into a write grant, nor a narrowed grant widened again.
    reader = _grant(home, store_path, agent="reader")
    for wider, base in (
        (["find", "remember"], reader),
        (["find", "walk", "path", "answer", "why", "remember"], dropped),
    ):
        with pytest.raises(GrantError, match="only be narrowed"):
            attenuate_grant(home, base, tools=wider)
    # Even a token attenuated by hand with a caveat that names remember cannot call it: caveats AND.
    forged = replace(
        reader,
        token=attenuate(
            reader.token,
            secret=home.store_secret(reader.store_id),
            new_caveats=[tool_name_caveat("(find|walk|path|answer|why|remember)")],
        ),
    )
    assert not forged.can_write
    gate = Gate(home, forged, load_agent(home, "reader"), forged.store_id)
    assert gate.authorize("remember", REMEMBER_ARGS).reason_code == "CAVEAT_NOT_SATISFIED"


# One bad token file never takes anything down --------------------------------------------------------------


def _bad_tokens(home: Home, good: Path) -> dict[str, str]:
    """Four kinds of file that are not grants, beside a good one; each name to the reason it must give."""
    folder = good.parent
    body = json.loads(good.read_text())
    (folder / "old.v1.token").write_text(json.dumps({**body, "version": 1}))
    (folder / "future.open.token").write_text(json.dumps({**body, "version": 99}))
    (folder / "cut.open.token").write_text(good.read_text()[: len(good.read_text()) // 2])
    (folder / "noise.open.token").write_bytes(bytes(range(255, 191, -1)))
    (folder / "list.open.token").write_text("[1, 2]")
    return {
        "old.v1.token": "is a grant for the v1 tools; issue a new one.",
        "future.open.token": "is from another version of Edgewise; issue a new grant.",
        "cut.open.token": "is not a valid grant file: it is not JSON (cut off or overwritten?)",
        "noise.open.token": "is not a valid grant file: it is not text",
        "list.open.token": "is not a valid grant file: it is not a grant object",
    }


def test_bad_token_files_are_reported_and_skipped_and_the_good_grant_works(
    store_path: Path, home: Home, caplog: pytest.LogCaptureFixture
) -> None:
    from typer.testing import CliRunner

    from edgewise.cli import app
    from edgewise.grants import scan_grants

    grant = grant_for_store(home, store_path, agent="good", scope_path=SCOPES / "open.toml", ttl_seconds=3600)
    good = home.grant_path("good", grant.scope_id, grant.store_id)
    expected = _bad_tokens(home, good)
    before = {p.name: p.read_bytes() for p in good.parent.iterdir()}

    with caplog.at_level("WARNING", logger="edgewise.grants"):
        assert [g.token_id for g in list_grants(home)] == [grant.token_id]  # never a bad one
        list_grants(home)  # reported once per file, not on every call
    warned = [r.getMessage() for r in caplog.records if r.name == "edgewise.grants"]
    assert len(warned) == len(expected)
    valid, invalid = scan_grants(home)
    assert [g.token_id for g in valid] == [grant.token_id]
    assert {i.path.name: i.reason for i in invalid} == {
        name: f"{good.parent / name} {why}" for name, why in expected.items()
    }
    assert all(line.startswith("invalid grant: ") and "\n" not in line for line in warned)
    assert sorted(warned) == sorted(i.line for i in invalid)

    listed = CliRunner().invoke(app, ["grant", "list", "--home", str(home.root)])
    assert listed.exit_code == 0, listed.output
    rows = listed.output.splitlines()
    assert rows[0].startswith(f"good  {grant.scope_id}  active")
    assert sorted(rows[1:]) == sorted(i.line for i in invalid)

    with Edgewise.open(store_path, grant=good, home=home) as ew:
        assert ew.find("CSV export times out").nodes  # the good grant keeps working
    assert {p.name: p.read_bytes() for p in good.parent.iterdir()} == before  # nothing deleted or rewritten


def test_the_demo_starts_beside_bad_token_files(store_path: Path, tmp_path: Path) -> None:
    from starlette.testclient import TestClient

    from edgewise.demo.seed import ensure_grants, seeded
    from edgewise.hosted import host_app

    home = Home(tmp_path / "home")
    grants = ensure_grants(home, store_path, SCOPES)
    first = next(iter(grants.values()))
    _bad_tokens(home, home.grant_path(first.agent, first.scope_id, first.store_id))
    assert seeded(home, grants) is False  # this crashed on the first stale token
    app = host_app(store_path, home, scopes=SCOPES, bench=None, per_minute=1000, owner=True)
    with TestClient(app, base_url="http://127.0.0.1:7490") as c:
        agents = c.get("/api/agents")
        assert agents.status_code == 200
        assert {a["name"] for a in agents.json()["agents"]} >= set(grants)
        assert c.get("/api/sessions").status_code == 200
        assert c.get("/api/regions").status_code == 200
