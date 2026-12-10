"""The owner's lifecycle routes of the UI API (spec section 6, 12.3 and 13.3).

Reads: ``GET /api/lifecycle/<id>``, ``/api/rules``, ``/api/proposals``, ``/api/memory/<agent>`` and the
trace routes. Writes: ``POST /api/marks``, ``/api/rules/apply`` and ``/api/proposals/<seq>``, which exist
only on ``edgewise ui``, behind the Host guard, the cross-site 403 and the process's own token. Every
negative is tested: a link's view, ``edgewise host``, ``demo``, ``serve --http`` and the relay have no
write route, and a write that is refused changes nothing.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from starlette.testclient import TestClient

from edgewise import Edgewise, Home, Store, grant_for_store, lifecycle, pathmem, region
from edgewise.embed import HashEmbedder
from edgewise.hosted import host_app
from edgewise.mcp_server import Links, http_app
from edgewise.relay.service import Limits, build_service
from edgewise.trace import TraceLog, Tracer
from edgewise.ui_api import WRITE_TOKEN_HEADER, build_app
from tests.conftest import DIMS, SCOPES, build_store
from tests.test_walker_life import ATL_SCOPE

T1, T2, T5 = "Ticket:ATL-1", "Ticket:ATL-2", "Ticket:ATL-5"
DOC = "Doc:docs/export.md"
AS_OF = "2026-12-01"
LOCAL = "127.0.0.1:7470"
WRITES = ("/api/marks", "/api/rules/apply", "/api/proposals/1", "/api/write-token")
NOT_THERE = {"error": "Not found."}


class Setup:
    def __init__(self, tmp: Path, base: Path) -> None:
        self.path = tmp / "w.rl"
        shutil.copyfile(base, self.path)
        self.scopes = tmp / "scopes"
        self.scopes.mkdir()
        (self.scopes / "atl.toml").write_text(ATL_SCOPE)
        self.home = Home(tmp / "home")
        with Store.open(self.path, read_only=True) as s:
            self.sid = s.meta.store_id
        region.add(self.path, [self.scopes / "atl.toml"])

    def app(self, **kw: Any) -> Any:
        return build_app(self.path, self.home, scope_dir=self.scopes, bench_dir=None, **kw)

    def log(self) -> list[lifecycle.LogEntry]:
        return lifecycle.history(self.home, self.sid)

    def rules_file(self, text: str) -> Path:
        file = self.home.root / "rules" / f"{self.sid}.rules"
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text)
        return file

    def link(self, agent: str) -> tuple[str, Any]:
        g = grant_for_store(
            self.home,
            self.path,
            agent=agent,
            scope_path=self.scopes / "atl.toml",
            ttl_seconds=3600,
            brief=True,
            propose=True,
        )
        file = self.home.grant_path(g.agent, g.scope_id, g.store_id)
        return Links(self.home).add(file), g


@pytest.fixture(scope="module")
def base(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_store(tmp_path_factory.mktemp("ui-life") / "w.rl")


@pytest.fixture
def setup(base: Path, tmp_path: Path) -> Setup:
    return Setup(tmp_path, base)


@pytest.fixture
def owner(setup: Setup) -> Iterator[TestClient]:
    with TestClient(setup.app(writes=True), base_url=f"http://{LOCAL}") as c:
        yield c


def token(c: TestClient) -> dict[str, str]:
    return {WRITE_TOKEN_HEADER: c.get("/api/write-token").json()["token"]}


# The read routes ----------------------------------------------------------------------------------


def test_lifecycle_of_an_item_has_facts_winners_and_what_each_region_shows(
    setup: Setup, owner: TestClient
) -> None:
    setup.rules_file(f"outdated id {T1} replaced-by {T2} on 2026-11-03\n")
    assert owner.post("/api/rules/apply", json={}, headers=token(owner)).status_code == 200
    lifecycle.mark(setup.home, setup.sid, T1, "tag", "q4", op="add")
    got = owner.get(f"/api/lifecycle/{T1}?as_of={AS_OF}").json()
    assert got["id"] == T1
    assert got["as_of"] == f"{AS_OF}T00:00:00Z"
    kinds = {(f["source"], f["field"], f["value"]) for f in got["facts"]}
    assert ("rule", "status", "outdated") in kinds
    assert ("owner", "tag", "q4") in kinds
    status = next(f for f in got["fields"] if f["field"] == "status")
    assert status["value"] == "outdated"
    assert status["winner"]["source"] == "rule"
    (atl,) = [r for r in got["regions"] if r["region"].startswith("atl@")]
    assert (atl["status"], atl["successor"], atl["since"]) == ("outdated", T2, "2026-11-03")
    assert atl["tags"] == ["q4"]
    assert owner.get(f"/api/lifecycle/{T5}").json()["fields"] == []
    assert owner.get("/api/lifecycle/Ticket:NOPE-9").status_code == 404
    assert owner.get(f"/api/lifecycle/{T1}?as_of=yesterday").status_code == 400


def test_a_member_hidden_from_a_region_is_not_in_that_regions_row(setup: Setup, owner: TestClient) -> None:
    lifecycle.mark(setup.home, setup.sid, "Ticket:BCN-3", "status", "outdated")
    got = owner.get("/api/lifecycle/Ticket:BCN-3").json()
    assert [f["value"] for f in got["facts"]] == ["outdated"]
    assert not [r for r in got["regions"] if r["region"].startswith("atl@")]


def test_rules_lists_lines_with_counts_and_where_it_stands(setup: Setup, owner: TestClient) -> None:
    assert owner.get("/api/rules").json() == {
        "path": str(setup.home.root / "rules" / f"{setup.sid}.rules"),
        "exists": False,
        "applied": None,
        "in_sync": False,
        "lines": [],
        "diagnostics": [],
        "fences": 0,
    }
    setup.rules_file(f"# Atlas\noutdated id {T1}\nbadge truth id {DOC}\ntag q4 label Ticket\n")
    draft = owner.get("/api/rules").json()
    assert draft["exists"]
    assert not draft["in_sync"]
    assert draft["applied"] is None
    assert [(r["n"], r["kind"], r["matched"]) for r in draft["lines"]] == [
        (1, None, None),
        (2, "Outdated", 1),
        (3, "SetBadge", 1),
        (4, "SetTag", 5),
    ]
    owner.post("/api/rules/apply", json={}, headers=token(owner))
    done = owner.get("/api/rules").json()
    assert done["in_sync"] is True
    assert done["applied"]["seq"] == 1
    setup.rules_file('outdated folderr "a"\n')
    broken = owner.get("/api/rules").json()
    assert broken["diagnostics"][0]["severity"] == "error"
    assert broken["diagnostics"][0]["line"] == 1


def test_proposals_and_memory_are_counts_for_the_owner(setup: Setup, owner: TestClient) -> None:
    lifecycle.propose(setup.home, setup.sid, "product", T1, "status", "outdated")
    lifecycle.propose(setup.home, setup.sid, "product", T5, "tag", "stale")
    lifecycle.reject(setup.home, setup.sid, 2)
    got = owner.get("/api/proposals").json()
    assert [
        (p["seq"], p["state"], p["agent"], p["subject"], p["field"], p["value"]) for p in got["proposals"]
    ] == [
        (1, "open", "product", T1, "status", "outdated"),
        (2, "rejected", "product", T5, "tag", "stale"),
    ]
    assert got["proposals"][1]["answered"] == 3
    assert got["shortcuts"] == []
    # path memory: counts only
    (r,) = (r for r in _regions(setup) if r.scope == "atl")
    with Store.open(setup.path, read_only=True) as st:
        members = frozenset(region.members(st, r.id))
    key = pathmem.derive_key(setup.home.store_secret(setup.sid))
    pathmem.PathMemory.open(
        setup.home.root, "product", r.id, key=key, members_digest=r.members_digest, live=members
    ).record("q", items=[T1, T2])
    assert owner.get("/api/memory/product").json() == {
        "agent": "product",
        "regions": [{"region": r.id, "verified": True, "items": 2, "patterns": 0, "tiles": 0}],
    }
    assert owner.get("/api/memory/nobody").json() == {"agent": "nobody", "regions": []}
    assert owner.get("/api/memory/Not%20An%20Agent").status_code == 404
    assert T1 not in json.dumps(owner.get("/api/memory/product").json())  # counts, not ids


def _regions(setup: Setup) -> list[region.Region]:
    with Store.open(setup.path, read_only=True) as st:
        return region.all_regions(st)


# A link's view has none of it ---------------------------------------------------------------------


def test_a_links_view_answers_every_lifecycle_route_as_a_path_that_is_not_there(
    setup: Setup, owner: TestClient
) -> None:
    secret, _ = setup.link("viewer")
    lifecycle.propose(setup.home, setup.sid, "product", T1, "status", "outdated")
    for path in (f"/api/lifecycle/{T1}", "/api/rules", "/api/proposals", "/api/memory/product", *WRITES):
        for send in (owner.get, owner.post):
            got = send(f"/v/{secret}{path}")
            assert got.status_code in (404, 405), (path, got.status_code)
            assert T1 not in got.text
    assert owner.get(f"/v/{secret}/api/rules").json() == NOT_THERE
    assert owner.get(f"/v/{secret}/api/lifecycle/{T1}").json() == owner.get(f"/v/{secret}/api/nope").json()
    assert not [e for e in setup.log() if e.kind == "MARK"]


# The write routes ---------------------------------------------------------------------------------


def test_marks_go_through_the_library_and_leave_its_receipts(setup: Setup, owner: TestClient) -> None:
    h = token(owner)
    got = owner.post(
        "/api/marks", json={"item": T1, "what": "outdated", "replaced_by": T2, "on": "2026-11-03"}, headers=h
    )
    assert got.status_code == 200, got.text
    assert [(f["seq"], f["field"], f["value"], f["at"]) for f in got.json()["written"]] == [
        (1, "status", "outdated", "2026-11-03"),
        (2, "replaced_by", T2, "2026-11-03"),
    ]
    owner.post("/api/marks", json={"item": T5, "what": "tag", "value": "Q4"}, headers=h)
    owner.post("/api/marks", json={"item": T5, "what": "badge", "value": "decision"}, headers=h)
    owner.post("/api/marks", json={"item": T1, "withdraw": "status"}, headers=h)
    assert [(e.kind, e.field, e.op, e.value) for e in setup.log()] == [
        ("MARK", "status", "set", "outdated"),
        ("MARK", "replaced_by", "set", T2),
        ("MARK", "tag", "add", "q4"),
        ("MARK", "decision", "set", "yes"),
        ("MARK", "status", "clear", ""),
    ]
    assert lifecycle.verify(setup.home, setup.sid) == []
    receipts = [json.loads(line) for line in setup.home.audit_path.read_text().splitlines()]
    assert [r["decision"] for r in receipts if r["tool_name"] == "lifecycle"] == ["MARK"] * 4


@pytest.mark.parametrize(
    ("body", "said"),
    [
        ({"item": "Ticket:NOPE-9", "what": "outdated"}, "No item 'Ticket:NOPE-9' in this store."),
        ({"item": T1, "what": "outdated", "replaced_by": "Ticket:NOPE-9"}, "No item 'Ticket:NOPE-9'"),
        ({"item": T1, "what": "retired"}, "what is one of:"),
        ({"item": T1, "what": "expires"}, "Say the value for expires."),
        ({"item": T1, "what": "badge", "value": "gold"}, "A badge is one of"),
        ({"item": T1, "what": "live", "on": "2026-11-03"}, "replaced_by and on go with outdated only."),
        ({"item": T1, "what": "outdated", "on": "yesterday"}, "not a date like 2026-11-03"),
        ({"item": T1, "what": "same", "value": T1}, "An item is the same as itself already."),
        ({"item": T1, "what": "pin"}, "Say the value for pin."),
        ({"what": "live"}, "Name the item to mark"),
        ({"item": T1, "withdraw": "colour"}, "withdraw is one of"),
        ([1, 2], "The body is one JSON object."),
    ],
)
def test_a_refused_mark_says_why_and_writes_nothing(
    setup: Setup, owner: TestClient, body: Any, said: str
) -> None:
    got = owner.post("/api/marks", json=body, headers=token(owner))
    assert got.status_code == 400
    assert said in got.json()["error"]
    assert setup.log() == []


def test_a_log_that_does_not_verify_refuses_a_mark_with_the_pinned_sentence(
    setup: Setup, owner: TestClient
) -> None:
    owner.post("/api/marks", json={"item": T1, "what": "outdated"}, headers=token(owner))
    log = lifecycle.log.log_path(setup.home, setup.sid)
    log.write_bytes(log.read_bytes().replace(b"outdated", b"live"))
    got = owner.post("/api/marks", json={"item": T2, "what": "outdated"}, headers=token(owner))
    assert got.status_code == 409
    assert got.json()["error"] == lifecycle.NOT_VERIFIED


def test_rules_apply_checks_previews_and_applies_like_the_command(setup: Setup, owner: TestClient) -> None:
    h = token(owner)
    text = f"outdated id {T1} replaced-by {T2}\nbadge truth id {DOC}\n"
    dry = owner.post("/api/rules/apply", json={"text": text, "dry_run": True}, headers=h).json()
    assert dry["applied"] is False
    assert dry["preview"]["regions"][0]["outdated"] == 1
    assert setup.log() == []
    assert not (setup.home.root / "rules").exists()  # a dry run saves nothing
    done = owner.post("/api/rules/apply", json={"text": text}, headers=h).json()
    assert done["applied"] is True
    assert done["entry"] == 1
    assert (setup.home.root / "rules" / f"{setup.sid}.rules").read_text() == text
    assert [(e.kind, e.field) for e in setup.log()] == [("RULES", "rules")]
    again = owner.post("/api/rules/apply", json={"text": text}, headers=h).json()
    assert again["entry"] is None  # the text in force: nothing recorded
    assert lifecycle.verify(setup.home, setup.sid) == []


def test_rules_apply_refuses_errors_and_widening_without_the_owners_step(
    setup: Setup, owner: TestClient
) -> None:
    h = token(owner)
    bad = owner.post("/api/rules/apply", json={"text": 'outdated folderr "a"\n'}, headers=h)
    assert bad.status_code == 422
    assert "line 1" in bad.json()["problems"][0]
    assert setup.log() == []
    from typer.testing import CliRunner

    from edgewise.cli import app

    CliRunner().invoke(app, ["agent", "add", "claude", "--home", str(setup.home.root)])
    wide = owner.post("/api/rules/apply", json={"text": "agent claude sees label Ticket\n"}, headers=h)
    assert wide.status_code == 409
    body = wide.json()
    assert body["widens"] is True
    assert body["preview"]["agents"][0]["gained"] > 0
    assert setup.log() == []
    assert not (setup.home.root / "rules").exists()
    ok = owner.post(
        "/api/rules/apply", json={"text": "agent claude sees label Ticket\n", "widen": True}, headers=h
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["scopes_written"] == 1


def test_proposals_are_answered_by_number(setup: Setup, owner: TestClient) -> None:
    lifecycle.propose(setup.home, setup.sid, "product", T1, "status", "outdated")
    lifecycle.propose(setup.home, setup.sid, "product", T5, "tag", "stale")
    h = token(owner)
    yes = owner.post("/api/proposals/1", json={"answer": "accept"}, headers=h)
    assert yes.status_code == 200
    assert (yes.json()["fact"]["source"], yes.json()["fact"]["subject"]) == ("owner", T1)
    no = owner.post("/api/proposals/2", json={"answer": "reject"}, headers=h)
    assert no.json() == {"seq": 2, "answer": "reject", "fact": None}
    again = owner.post("/api/proposals/1", json={"answer": "accept"}, headers=h)
    assert again.status_code == 400
    assert again.json()["error"] == "There is no open proposal 1."
    for bad in ({"answer": "maybe"}, {}, {"answer": 1}):
        assert owner.post("/api/proposals/1", json=bad, headers=h).status_code == 400
    assert owner.post("/api/proposals/abc", json={"answer": "accept"}, headers=h).status_code == 400


# The negatives: who may write ---------------------------------------------------------------------


def _write_requests(c: TestClient) -> list[tuple[str, dict[str, Any]]]:
    return [
        ("/api/marks", {"item": T1, "what": "outdated"}),
        ("/api/rules/apply", {"text": f"outdated id {T1}\n"}),
        ("/api/proposals/1", {"answer": "accept"}),
    ]


def test_a_write_without_the_token_or_with_a_wrong_one_is_refused(setup: Setup, owner: TestClient) -> None:
    lifecycle.propose(setup.home, setup.sid, "product", T1, "status", "outdated")
    for path, body in _write_requests(owner):
        for headers in (
            {},
            {WRITE_TOKEN_HEADER: ""},
            {WRITE_TOKEN_HEADER: "guess"},
            {"x-edgewise-token": "x" * 43},
        ):
            got = owner.post(path, json=body, headers=headers)
            assert got.status_code == 403, (path, headers)
            assert got.json() == {"error": "This change needs the owner's token."}
    assert [e.kind for e in setup.log()] == ["PROPOSE"]  # nothing was written
    assert not (setup.home.root / "rules").exists()


def test_a_write_must_be_json(setup: Setup, owner: TestClient) -> None:
    h = token(owner)
    for path, body in _write_requests(owner):
        got = owner.post(path, content=json.dumps(body), headers={**h, "content-type": "text/plain"})
        assert got.status_code == 415
        got = owner.post(path, data=body, headers=h)  # a form post, what another site's <form> sends
        assert got.status_code == 415
        assert (
            owner.post(
                path, content=b"{not json", headers={**h, "content-type": "application/json"}
            ).status_code
            == 400
        )
    assert setup.log() == []


def test_a_write_from_another_site_is_refused_even_with_the_token(setup: Setup, owner: TestClient) -> None:
    h = token(owner)
    for origin in ("http://attacker.example", "http://127.0.0.1.attacker.example", "null", "file://"):
        for path, body in _write_requests(owner):
            got = owner.post(path, json=body, headers={**h, "origin": origin})
            assert got.status_code == 403, (origin, path)
            assert got.content == b""  # the Host guard's own refusal, before any route runs
    assert setup.log() == []
    same = owner.post(
        "/api/marks", json={"item": T1, "what": "live"}, headers={**h, "origin": f"http://{LOCAL}"}
    )
    assert same.status_code == 200  # the control: the owner's own page


def test_a_write_to_a_rebound_name_is_refused_before_anything_else(setup: Setup, owner: TestClient) -> None:
    h = token(owner)
    for host in ("rebind.attacker.example:7470", "127.0.0.1.attacker.example", "attacker.example"):
        for path in WRITES:
            got = owner.post(path, json={}, headers={**h, "host": host})
            assert got.status_code == 421
            assert got.content == b""
        assert owner.get("/api/write-token", headers={"host": host}).status_code == 421
    assert setup.log() == []


def test_the_token_is_per_process_and_never_in_another_response(
    setup: Setup, base: Path, tmp_path: Path
) -> None:
    other = Setup(tmp_path / "second", base) if (tmp_path / "second").mkdir() is None else None
    assert other is not None
    with (
        TestClient(setup.app(writes=True), base_url=f"http://{LOCAL}") as a,
        TestClient(other.app(writes=True), base_url=f"http://{LOCAL}") as b,
    ):
        ta, tb = token(a), token(b)
        assert ta != tb
        assert len(ta[WRITE_TOKEN_HEADER]) >= 40
        got = b.post("/api/marks", json={"item": T1, "what": "live"}, headers=ta)  # another process's token
        assert got.status_code == 403
        for path in ("/api/viewer", "/api/agents", "/api/rules", "/api/schema", "/api/receipts"):
            assert ta[WRITE_TOKEN_HEADER] not in a.get(path).text, path


def test_a_server_built_without_writes_has_no_write_route_and_no_token(setup: Setup) -> None:
    with TestClient(setup.app(), base_url=f"http://{LOCAL}") as c:
        assert c.get("/api/write-token").status_code == 404
        for path, body in _write_requests(c):
            for headers in ({}, {WRITE_TOKEN_HEADER: "x"}):
                got = c.post(path, json=body, headers=headers)
                assert got.status_code in (404, 405), path
        assert c.get("/api/viewer").json() == {"owner": True}
    assert setup.log() == []


def test_writes_are_refused_on_a_server_with_no_owner_view(setup: Setup) -> None:
    with pytest.raises(ValueError, match="owner's view"):
        setup.app(writes=True, owner=False)


def test_only_edgewise_ui_builds_the_app_with_writes(setup: Setup, monkeypatch: pytest.MonkeyPatch) -> None:
    """``edgewise ui`` passes ``writes=True``; ``demo``, ``host``, ``serve --http`` and the relay never do."""
    import uvicorn
    from typer.testing import CliRunner

    from edgewise.cli import app

    started: list[Any] = []
    monkeypatch.setattr(uvicorn, "run", lambda a, **kw: started.append(a))
    runner = CliRunner()
    home = str(setup.home.root)
    assert runner.invoke(app, ["ui", "--store", str(setup.path), "--home", home]).exit_code == 0
    with TestClient(started[-1], base_url=f"http://{LOCAL}") as c:
        assert c.get("/api/write-token").status_code == 200
        assert c.get("/api/viewer").json() == {"owner": True}
    for argv in (["host", "--store", str(setup.path)], ["serve", "--http", "--store", str(setup.path)]):
        assert runner.invoke(app, [*argv, "--home", home]).exit_code == 0
        with TestClient(started[-1], base_url=f"http://{LOCAL}") as c:
            for path in WRITES:
                assert c.post(path, json={}, headers={WRITE_TOKEN_HEADER: "x"}).status_code in (404, 405, 421)


def test_no_other_server_answers_a_write_route(setup: Setup, tmp_path: Path) -> None:
    """The demo's owner view, the public host, the relay and the MCP server: a write route is a path that
    is not there, whatever token is sent, and nothing is written."""
    home = Home(tmp_path / "demo-home")
    grants = {"open": _grant(home, setup, "demo")}
    servers: dict[str, Any] = {
        "demo": host_app(
            setup.path, home, scopes=setup.scopes, bench=None, per_minute=10_000, grants=grants, owner=True
        ),
        "host": host_app(
            setup.path, Home(tmp_path / "host-home"), scopes=SCOPES, bench=None, per_minute=10_000
        ),
        "serve --http": http_app(setup.path, Home(tmp_path / "serve-home")),
        "relay": build_service(
            home=Home(tmp_path / "relay-home"), limits=Limits(per_address_per_minute=10_000)
        ),
    }
    for name, srv in servers.items():
        with TestClient(srv, base_url=f"http://{LOCAL}") as c:
            for prefix in ("", "/v/open"):
                for path in WRITES:
                    for send in (c.post, c.put, c.patch, c.delete):
                        got = send(prefix + path, headers={WRITE_TOKEN_HEADER: "x"})
                        assert got.status_code in (404, 405, 421), (name, prefix, path, got.status_code)
            assert c.get("/api/write-token").status_code in (404, 405, 421), name
    assert lifecycle.history(home, setup.sid) == []
    assert lifecycle.history(Home(tmp_path / "host-home"), setup.sid) == []


def _grant(home: Home, setup: Setup, agent: str) -> Path:
    g = grant_for_store(home, setup.path, agent=agent, scope_path=setup.scopes / "atl.toml", ttl_seconds=600)
    return home.grant_path(g.agent, g.scope_id, g.store_id)


# The trace routes (12.3) --------------------------------------------------------------------------


def _walk_as(setup: Setup, agent: str, log: TraceLog) -> str:
    """One brief and one find as ``agent``, traced into ``log``; the question's session id."""
    secret_unused, g = setup.link(agent)
    del secret_unused
    with Edgewise.open(
        setup.path, grant=g, home=setup.home, embedder=HashEmbedder(DIMS), as_of=AS_OF, tracer=Tracer(log=log)
    ) as ew:
        s = ew.start("what blocks the export")
        ew.find("CSV export never finishes", session=s)
        ew.brief("What blocks the CSV export?", session=s)
        return s.id


def test_the_owner_reads_every_sessions_traces_a_link_only_its_own(setup: Setup) -> None:
    log = TraceLog()
    mine, _ = setup.link("link-a")
    theirs = _walk_as(setup, "link-b", log)
    own = _walk_as(setup, "link-a", log)
    secret_a = Links(setup.home).list()  # the link of link-a was added by setup.link above
    assert len(secret_a) >= 2
    with TestClient(setup.app(traces=log), base_url=f"http://{LOCAL}") as c:
        owner_view = c.get(f"/api/sessions/{theirs}/trace").json()
        assert owner_view["session"] == theirs
        assert [t["tool"] for t in owner_view["traces"]] == ["find", "brief"]
        assert [t["call"] for t in owner_view["traces"]] == [1, 2]
        assert c.get(f"/api/sessions/{own}/trace").json()["traces"][0]["agent"] == "link-a"
        assert c.get("/api/sessions/00000000/trace").status_code == 404
        # a link's view: its own grant's session, rounded to the millisecond; the other's is not there
        got = c.get(f"/v/{mine}/api/sessions/{own}/trace")
        assert got.status_code == 200
        assert {t["agent"] for t in got.json()["traces"]} == {"link-a"}
        for t in got.json()["traces"]:
            assert all(round(ms, 3) == ms for ms in t["ms"].values())
        other = c.get(f"/v/{mine}/api/sessions/{theirs}/trace")
        unknown = c.get(f"/v/{mine}/api/sessions/00000000/trace")
        assert other.status_code == unknown.status_code == 404
        assert other.json() == unknown.json()


def test_a_trace_names_members_only_and_never_a_question_or_a_rule(setup: Setup) -> None:
    setup.rules_file(f'outdated id {T1} replaced-by {T2} on 2026-11-03\npin {T2} for "csv export"\n')
    log = TraceLog()
    with TestClient(setup.app(writes=True, traces=log), base_url=f"http://{LOCAL}") as c:
        assert c.post("/api/rules/apply", json={}, headers=token(c)).status_code == 200
        sid = _walk_as(setup, "link-a", log)
        text = c.get(f"/api/sessions/{sid}/trace").text
    members = {"Project:ATL", T1, T2, T5, DOC}
    ids = set(
        __import__("re").findall(r"(?:Project|Ticket|Doc|Person|Decision|Commit):[A-Za-z0-9_./-]+", text)
    )
    assert ids <= members, ids - members
    for word in ("CSV export never finishes", "What blocks", "csv export", "BCN"):
        assert word not in text


def test_the_trace_routes_say_not_found_with_no_trace_log(setup: Setup) -> None:
    with TestClient(setup.app(), base_url=f"http://{LOCAL}") as c:
        assert c.get("/api/sessions/c0111de5/trace").status_code == 404
