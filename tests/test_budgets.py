"""Budgets per tool and per model (budgets.py): the pin in the signed token, the guard before dispatch, the
walker's hook, and the paths that must not serve a budgeted grant unmetered."""

from __future__ import annotations

import json
import shutil
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest import mock

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from pydantic import ValidationError
from ratchet_core import CaveatKind

from edgewise import audit, ledger
from edgewise.budgets import Budget, BudgetGuard, ModelBudget, OverBudget, ToolBudget
from edgewise.grants import (
    Gate,
    Grant,
    GrantError,
    GrantRequest,
    Home,
    grant_for_store,
    grants_for_store,
    load_agent,
    narrow_grant,
    scope_digest,
    verify_grant,
)
from edgewise.scope import Scope
from edgewise.walker import Edgewise, EdgewiseDenied, EdgewiseError, EdgewiseOverBudget

ROOT = Path(__file__).resolve().parents[1]
V2 = ROOT / "scopes" / "v2"
SCOPE = V2 / "claude.toml"
TTL = 400 * 86400  # long enough for every jump the fake clock makes
NOON = datetime(2026, 12, 10, 12, 30, tzinfo=UTC).timestamp()


class Clock:
    """A clock the tests move by hand: ``time.time`` and the guard both read it."""

    def __init__(self, at: float) -> None:
        self.at = at

    def __call__(self) -> float:
        return self.at

    def move(self, seconds: float) -> None:
        self.at += seconds

    def set(self, hhmm: str, day: int = 10) -> None:
        h, m = (int(x) for x in hhmm.split(":"))
        self.at = datetime(2026, 12, day, h, m, tzinfo=UTC).timestamp()


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    """One clock for the audit entries (``time.time``, which Ratchet stamps them with) and the guard."""
    c = Clock(NOON)
    monkeypatch.setattr("time.time", c)
    return c


def _grant(home: Home, store: Path, agent: str, budget: Budget | None, **kw: Any) -> Grant:
    return grant_for_store(home, store, agent=agent, scope_path=SCOPE, ttl_seconds=TTL, budget=budget, **kw)


def _receipts(home: Home) -> list[audit.Receipt]:
    return [r for r in audit.read_receipts(home.audit_path) if r.decision == "RESULT"]


FIND_3 = Budget(tools={"find": ToolBudget(calls=3, per="1h")})


# The data model ------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("body", "why"),
    [
        ({}, "at least one"),
        ({"tools": {"search": {"calls": 1, "per": "1h"}}}, "not an Edgewise tool"),
        ({"tools": {"find": {"calls": 0, "per": "1h"}}}, "greater than or equal"),
        ({"tools": {"find": {"calls": 1_000_001, "per": "1h"}}}, "less than or equal"),
        ({"tools": {"find": {"calls": True, "per": "1h"}}}, "valid integer"),
        ({"tools": {"find": {"calls": 1}}}, "come together"),
        ({"tools": {"find": {"per": "1h", "hours": "09:00-17:00"}}}, "come together"),
        ({"tools": {"find": {}}}, "calls, hours or both"),
        ({"tools": {"find": {"calls": 1, "per": "30s"}}}, "time span"),
        ({"tools": {"find": {"calls": 1, "per": "32d"}}}, "31 days"),
        ({"tools": {"find": {"hours": "09:00-09:00"}}}, "same minute"),
        ({"tools": {"find": {"hours": "9-17"}}}, "window of UTC hours"),
        ({"tools": {"find": {"hours": "24:00-06:00"}}}, "window of UTC hours"),
        ({"tools": {"find": {"calls": 1, "per": "1h", "burst": 2}}}, "Extra inputs"),
        ({"model": {"name": "gpt", "pool": "c/gpt", "per": "1h"}}, "chars, calls or both"),
        ({"model": {"name": "", "pool": "c/gpt", "calls": 1, "per": "1h"}}, "at least 1 character"),
    ],
)
def test_a_budget_that_is_not_whole_is_refused(body: dict[str, Any], why: str) -> None:
    with pytest.raises(ValidationError, match=why):
        Budget.model_validate(body)


def test_the_digest_is_over_sorted_compact_json() -> None:
    a = Budget.model_validate(
        {
            "tools": {"walk": {"per": "1h", "calls": 10}, "find": {"hours": "22:00-06:00"}},
            "model": {"per": "1d", "pool": "c/gpt", "name": "gpt", "chars": 5000},
        }
    )
    b = Budget.model_validate(json.loads(a.canonical()))
    assert a == b
    assert a.digest == b.digest
    assert a.canonical() == (
        '{"model":{"chars":5000,"name":"gpt","per":"1d","pool":"c/gpt"},'
        '"tools":{"find":{"hours":"22:00-06:00"},"walk":{"calls":10,"per":"1h"}}}'
    )
    assert a.longest == 86400


# A grant without a budget is what it always was -----------------------------------------------------------


def test_a_grant_without_a_budget_is_unchanged(v2_store_path: Path, tmp_path: Path) -> None:
    home = Home(tmp_path / "home")
    grant = _grant(home, v2_store_path, "plain", None)
    verify_grant(home, grant)
    assert grant.budget is None
    scope = Scope.from_toml(SCOPE.read_text())
    # The call the gate builds: exactly the issued scope, digest and region.
    assert grant.call_args() == {
        "scope": "claude",
        "scope_digest": scope_digest(scope),
        "region": scope.region_id,
    }
    # The token: exactly the six caveats every grant has always had, and no budget pin.
    kinds = [c.kind for c in grant.token.caveats]
    keys = [c.params.get("key") for c in grant.token.caveats if c.kind is CaveatKind.ARG_CONSTRAINT]
    assert keys == ["scope", "scope_digest", "region"]
    assert kinds.count(CaveatKind.ARG_CONSTRAINT) == 3
    # The file: the fields it always had, in their order, and it loads back to the same bytes.
    path = home.grant_path("plain", "claude", grant.store_id)
    body = json.loads(path.read_text())
    assert list(body) == [
        "version",
        "agent",
        "fingerprint",
        "store_id",
        "scope_id",
        "scope_digest",
        "region",
        "issued_at",
        "expires_at",
        "token_id",
        "scope",
        "token",
    ]
    again = Grant.load(path)
    assert again == grant
    assert again.to_json() == path.read_text()
    # A walker on it has no guard, and its receipts are what they were.
    with Edgewise.open(v2_store_path, grant=grant, home=home) as ew:
        assert ew.budget_guard is None
        ew.find("query planner")
    (receipt,) = _receipts(home)
    assert receipt.reason == "OK"


def test_narrowing_and_attenuating_keep_the_budget(v2_store_path: Path, tmp_path: Path) -> None:
    from edgewise.grants import attenuate_grant

    home = Home(tmp_path / "home")
    grant = _grant(home, v2_store_path, "keeper", FIND_3)
    shorter = attenuate_grant(home, grant, ttl_seconds=3600)
    assert shorter.budget == FIND_3
    verify_grant(home, shorter)
    narrower_text = SCOPE.read_text().replace("depth = 3", "depth = 2", 1)
    narrowed = narrow_grant(home, grant, Scope.from_toml(narrower_text), narrower_text)
    assert narrowed.budget == FIND_3
    verify_grant(home, narrowed)
    assert narrowed.call_args()["budget"] == FIND_3.digest


# The pin --------------------------------------------------------------------------------------------------


def _edit(path: Path, change: Any) -> Grant:
    body = json.loads(path.read_text())
    change(body)
    path.write_text(json.dumps(body, indent=2))
    return Grant.load(path)


def test_a_budget_edited_removed_or_added_fails_verification(v2_store_path: Path, tmp_path: Path) -> None:
    home = Home(tmp_path / "home")
    grant = _grant(home, v2_store_path, "pinned", FIND_3)
    path = home.grant_path("pinned", "claude", grant.store_id)
    verify_grant(home, Grant.load(path))
    assert Grant.load(path).budget == FIND_3
    original = path.read_text()

    def widen(body: dict[str, Any]) -> None:
        body["budget"]["tools"]["find"]["calls"] = 300

    cases = [
        (widen, "its budget is not the one its token was signed for"),
        (lambda body: body.pop("budget"), "its token pins a budget the file does not hold"),
    ]
    for change, why in cases:
        path.write_text(original)
        forged = _edit(path, change)
        with pytest.raises(GrantError, match=why):
            verify_grant(home, forged)
        # A walker that skipped the check would still be refused by Ratchet: the call does not match.
        with Edgewise.open(v2_store_path, grant=forged, home=home) as ew, pytest.raises(EdgewiseDenied):
            ew.find("query planner")

    plain = _grant(home, v2_store_path, "plain", None)
    plain_path = home.grant_path("plain", "claude", plain.store_id)
    added = _edit(plain_path, lambda body: body.update(budget=json.loads(FIND_3.canonical())))
    with pytest.raises(GrantError, match="its budget is not pinned by its token"):
        verify_grant(home, added)


def test_a_grant_whose_budget_does_not_verify_is_not_served(v2_store_path: Path, tmp_path: Path) -> None:
    from edgewise.mcp_server import Links

    home = Home(tmp_path / "home")
    grant = _grant(home, v2_store_path, "pinned", FIND_3)
    path = home.grant_path("pinned", "claude", grant.store_id)

    def swap(body: dict[str, Any]) -> None:
        body["budget"]["tools"] = {"walk": {"hours": "00:00-23:59"}}

    _edit(path, swap)
    with pytest.raises(GrantError, match="its budget is not the one its token was signed for"):
        Links(home).add(path)
    from edgewise.grants import scan_grants

    good, bad = scan_grants(home)
    assert not good
    assert "its budget is not the one its token was signed for" in bad[0].reason


# Tool calls ------------------------------------------------------------------------------------------------


def test_n_calls_pass_the_next_is_refused_and_the_window_slides(
    v2_store_path: Path, tmp_path: Path, clock: Clock
) -> None:
    home = Home(tmp_path / "home")
    grant = _grant(home, v2_store_path, "counted", FIND_3)
    with Edgewise.open(v2_store_path, grant=grant, home=home) as ew:
        for _ in range(3):
            ew.find("query planner")
            clock.move(60)
        with pytest.raises(EdgewiseOverBudget) as refused:
            ew.find("query planner")
        assert refused.value.kind == "calls"
        # The first call was at 12:30, so the window has room again from 13:30.
        assert str(refused.value) == (
            "This role's budget for find is 3 calls per 1h and all are used; "
            "the next call is allowed after 13:30 UTC."
        )
        with pytest.raises(EdgewiseError) as other:  # another tool has no budget: refused for its own reason
            ew.path("Project:QRY", "Project:LNT")
        assert not isinstance(other.value, EdgewiseOverBudget)
        last = _receipts(home)[-2]
        assert last.reason == "OVER_BUDGET"
        assert last.error == str(refused.value)
        assert last.budget is not None  # the question's own budget, as on every refusal after resolve
        clock.set("13:29")
        with pytest.raises(EdgewiseOverBudget):
            ew.find("query planner")
        clock.set("13:30")
        clock.move(1)
        ew.find("query planner")  # the first call left the window
        with pytest.raises(EdgewiseOverBudget, match="after 13:31 UTC"):
            ew.find("query planner")
    reasons = [r.reason for r in _receipts(home)]
    assert reasons == ["OK", "OK", "OK", "OVER_BUDGET", "REFUSED", "OVER_BUDGET", "OK", "OVER_BUDGET"]


def test_refused_calls_count_and_denied_ones_do_not(
    v2_store_path: Path, tmp_path: Path, clock: Clock
) -> None:
    home = Home(tmp_path / "home")
    budget = Budget(tools={"walk": ToolBudget(calls=2, per="1h")})
    grant = _grant(home, v2_store_path, "walker", budget)
    with Edgewise.open(v2_store_path, grant=grant, home=home) as ew:
        # Refused by the walker (an id the question never returned): the call ran, so it counts.
        with pytest.raises(EdgewiseError) as e:
            ew.walk("Ticket:QRY-1")
        assert not isinstance(e.value, EdgewiseOverBudget)
        # A call Ratchet denies never ran: a read grant asking for remember leaves a DENY and no RESULT.
        for _ in range(3):
            assert not ew.gate.authorize("remember", {}).allowed
        assert [r.decision for r in audit.read_receipts(home.audit_path)][-1] == "DENY"
        with pytest.raises(EdgewiseError) as e:
            ew.walk("Ticket:QRY-1")
        assert not isinstance(e.value, EdgewiseOverBudget)
        with pytest.raises(EdgewiseOverBudget):
            ew.walk("Ticket:QRY-1")


def test_the_pool_refuses_when_its_characters_are_spent(
    v2_store_path: Path, tmp_path: Path, clock: Clock
) -> None:
    home = Home(tmp_path / "home")
    one, two = grants_for_store(
        home,
        v2_store_path,
        [
            GrantRequest("one", SCOPE, TTL, budget=_pool("crew/gpt-4o", chars=1000)),
            GrantRequest("two", SCOPE, TTL, budget=_pool("crew/gpt-4o", chars=1000)),
        ],
    )
    gate = Gate(home, one, load_agent(home, "one"), one.store_id)
    guard = BudgetGuard(home, two, clock)
    assert guard.check("find").chars_left == 1000
    gate.receipt("find", {"session_id": "s", "chars": 600}, "OK")
    clock.move(600)
    assert guard.check("find").chars_left == 400
    gate.receipt("walk", {"session_id": "s", "chars": 400}, "BUDGET_EXHAUSTED")
    with pytest.raises(OverBudget) as refused:
        guard.check("walk")
    assert refused.value.kind == "model_chars"
    # 600 characters leave the window at 13:30, and then 400 of 1000 are spent.
    assert str(refused.value) == (
        "This role's budget for its model gpt-4o is 1000 characters per 1h and all are used; "
        "the next call is allowed after 13:30 UTC."
    )
    clock.set("13:30")
    clock.move(1)
    assert guard.check("walk").chars_left == 600
    guard.close()


# Hours -----------------------------------------------------------------------------------------------------


def _guard(home: Home, grant: Grant, clock: Clock) -> BudgetGuard:
    Gate(home, grant, load_agent(home, grant.agent), grant.store_id)  # makes the log, as a walker does
    return BudgetGuard(home, grant, clock)


@pytest.mark.parametrize(
    ("hours", "at", "allowed", "next_at"),
    [
        ("09:00-17:00", "08:59", False, "09:00 UTC"),
        ("09:00-17:00", "09:00", True, None),
        ("09:00-17:00", "16:59", True, None),
        ("09:00-17:00", "17:00", False, "2026-12-11 09:00 UTC"),
        ("22:00-06:00", "21:59", False, "22:00 UTC"),
        ("22:00-06:00", "22:00", True, None),
        ("22:00-06:00", "23:59", True, None),
        ("22:00-06:00", "00:00", True, None),
        ("22:00-06:00", "05:59", True, None),
        ("22:00-06:00", "06:00", False, "22:00 UTC"),
    ],
)
def test_hours_including_a_window_that_wraps_midnight(
    v2_store_path: Path, tmp_path: Path, clock: Clock, hours: str, at: str, allowed: bool, next_at: str | None
) -> None:
    home = Home(tmp_path / "home")
    grant = _grant(home, v2_store_path, "nightly", Budget(tools={"walk": ToolBudget(hours=hours)}))
    guard = _guard(home, grant, clock)
    clock.set(at)
    clock.move(30)  # mid-minute
    if allowed:
        assert guard.check("walk").chars_left is None
    else:
        with pytest.raises(OverBudget) as refused:
            guard.check("walk")
        assert refused.value.kind == "hours"
        start, end = hours.split("-")
        assert str(refused.value) == (
            f"This role may call walk only between {start} and {end} UTC; "
            f"the next call is allowed after {next_at}."
        )
    assert guard.check("find").chars_left is None  # a tool without a budget is never refused by one
    guard.close()


# The model pool --------------------------------------------------------------------------------------------


def _pool(pool: str, **limits: Any) -> Budget:
    return Budget(model=ModelBudget(name="gpt-4o", pool=pool, per="1h", **limits))


def test_a_model_pool_is_shared_across_grants_and_servers(
    v2_store_path: Path, tmp_path: Path, clock: Clock
) -> None:
    home = Home(tmp_path / "home")
    one, two, other = grants_for_store(
        home,
        v2_store_path,
        [
            GrantRequest("one", SCOPE, TTL, budget=_pool("crew/gpt-4o", calls=3)),
            GrantRequest("two", SCOPE, TTL, budget=_pool("crew/gpt-4o", calls=3)),
            GrantRequest("other", SCOPE, TTL, budget=_pool("crew/claude", calls=3)),
        ],
    )
    with (
        Edgewise.open(v2_store_path, grant=one, home=home) as a,
        Edgewise.open(v2_store_path, grant=two, home=home) as b,
        Edgewise.open(v2_store_path, grant=other, home=home) as c,
    ):
        a.find("query planner")
        clock.move(10)
        b.find("query planner")
        clock.move(10)
        a.find("query planner")
        for ew in (a, b):
            with pytest.raises(EdgewiseOverBudget) as refused:
                ew.find("query planner")
            assert refused.value.kind == "model_calls"
            # The same sentence for both: it names this role's own budget and nobody else's calls.
            assert str(refused.value) == (
                "This role's budget for its model gpt-4o is 3 calls per 1h and all are used; "
                "the next call is allowed after 13:30 UTC."
            )
        for _ in range(3):  # another pool's budget is its own
            c.find("query planner")
        with pytest.raises(EdgewiseOverBudget):
            c.find("query planner")


def test_the_pool_counts_characters_and_caps_every_call(
    v2_store_path: Path, tmp_path: Path, clock: Clock
) -> None:
    home = Home(tmp_path / "home")
    limit = 2500
    one, two = grants_for_store(
        home,
        v2_store_path,
        [
            GrantRequest("one", SCOPE, TTL, budget=_pool("crew/gpt-4o", chars=limit), brief=True),
            GrantRequest("two", SCOPE, TTL, budget=_pool("crew/gpt-4o", chars=limit), brief=True),
        ],
    )
    spent: list[int] = []
    own = {"one": 0, "two": 0}
    refused: EdgewiseOverBudget | None = None
    cut = 0
    with (
        Edgewise.open(v2_store_path, grant=one, home=home) as a,
        Edgewise.open(v2_store_path, grant=two, home=home) as b,
    ):
        texts = ["query planner tickets", "lint rules", "telemetry docs", "search index decisions"]
        for n in range(12):
            ew = (a, b)[n % 2]
            left = limit - sum(spent)
            try:
                result = ew.find(texts[n % len(texts)], k=3)
            except EdgewiseOverBudget as e:  # only once the pool is spent to the last character
                refused, left_then = e, left
                break
            assert result.spent.chars <= left  # never more than the pool had left
            own[ew.gate.grant.agent] += result.spent.chars
            # The result and the receipt carry the question's own budget, uncapped: the ledger
            # subtracts it from the scope's limits.
            assert result.budget.chars_left == 12000 - own[ew.gate.grant.agent]
            assert _receipts(home)[-1].budget == result.budget.model_dump()
            spent.append(result.spent.chars)
            cut += result.budget_exhausted and result.budget.items_left > 0  # cut by the pool, not the scope
            clock.move(5)
    assert cut  # some call returned less than it would have without the pool
    if refused is not None:
        assert refused.kind == "model_chars"
        assert left_then <= 0
    assert sum(spent) <= limit
    assert sum(spent) > limit // 2  # the pool was really spent, not refused early
    assert all(own.values())  # both roles drew on it
    # The receipts say the same: the window's characters never pass the pool's.
    counted = [r for r in _receipts(home) if r.reason != "OVER_BUDGET"]
    assert sum(r.chars for r in counted) == sum(spent) <= limit


def test_a_brief_larger_than_the_pool_has_left_is_not_returned(
    v2_store_path: Path, tmp_path: Path, clock: Clock
) -> None:
    home = Home(tmp_path / "home")
    grant = _grant(home, v2_store_path, "briefed", _pool("crew/gpt-4o", chars=40), brief=True)
    with Edgewise.open(v2_store_path, grant=grant, home=home) as ew:
        result = ew.brief("Which tickets in the query engine project are about the planner?")
    assert result.text == ""
    assert result.budget_exhausted
    assert result.message is not None
    assert "this role's model budget has 40 characters left" in result.message
    (receipt,) = _receipts(home)
    assert receipt.chars == 0
    assert receipt.reason == "BUDGET_EXHAUSTED"


# The guard against a model in plain Python ----------------------------------------------------------------

SECONDS = {"m": 60, "h": 3600, "d": 86400}


def _seconds(span: str) -> int:
    return int(span[:-1]) * SECONDS[span[-1]]


def reference(
    log: Path, now: float, budget: Budget, chain: set[str], pool: set[str], tool: str
) -> tuple[Any, ...]:
    """The decision, worked out from the audit log alone, without Relate and without budgets.py's code."""
    counted = []
    for line in log.read_text().splitlines():
        e = json.loads(line)
        if e["decision"] != "RESULT" or e["reason_code"] == "OVER_BUDGET":
            continue
        counted.append(
            (e["timestamp"], e["token_id"], e["tool_name"], json.loads(e["args_digest"]).get("chars", 0))
        )
    spec = budget.tools.get(tool)
    if spec is not None and spec.hours is not None:
        a, b = spec.hours.split("-")
        start = int(a[:2]) * 60 + int(a[3:])
        end = int(b[:2]) * 60 + int(b[3:])
        minute = int((now % 86400) // 60)
        inside = start <= minute < end if start < end else (minute >= start or minute < end)
        if not inside:
            return ("hours",)
    if spec is not None and spec.calls is not None and spec.per is not None:
        per = _seconds(spec.per)
        used = sum(1 for at, tok, name, _ in counted if tok in chain and name == tool and at > now - per)
        if used >= spec.calls:
            return ("calls",)
    m = budget.model
    if m is None:
        return ("ok", None)
    per = _seconds(m.per)
    window = [(at, chars) for at, tok, _, chars in counted if tok in pool and at > now - per]
    if m.calls is not None and len(window) >= m.calls:
        return ("model_calls",)
    if m.chars is None:
        return ("ok", None)
    left = m.chars - sum(chars for _, chars in window)
    return ("model_chars",) if left <= 0 else ("ok", left)


PROPERTY_BUDGETS = [
    Budget(
        tools={"find": ToolBudget(calls=3, per="1h"), "walk": ToolBudget(hours="22:00-06:00")},
        model=ModelBudget(name="gpt-4o", pool="crew/gpt-4o", chars=2000, calls=6, per="2h"),
    ),
    Budget(
        tools={"walk": ToolBudget(calls=2, per="30m", hours="08:00-20:00")},
        model=ModelBudget(name="gpt-4o", pool="crew/gpt-4o", chars=2000, calls=6, per="2h"),
    ),
    Budget(model=ModelBudget(name="sonnet", pool="crew/sonnet", chars=1000, per="1h")),
]


@pytest.fixture(scope="module")
def property_home(v2_store_path: Path, tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, list[Grant]]:
    root = tmp_path_factory.mktemp("budget-property")
    home = Home(root / "home")
    grants = grants_for_store(
        home,
        v2_store_path,
        [GrantRequest(f"agent-{n}", SCOPE, TTL, budget=b) for n, b in enumerate(PROPERTY_BUDGETS)],
    )
    return home.root, grants


@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(
    steps=st.lists(
        st.tuples(
            st.integers(0, 2),  # which grant calls
            st.sampled_from(["find", "walk", "why"]),
            st.integers(0, 5400),  # seconds since the step before
            st.integers(0, 700),  # characters the call returns, if allowed
            st.sampled_from(["OK", "REFUSED", "BUDGET_EXHAUSTED"]),
        ),
        min_size=1,
        max_size=40,
    ),
    start=st.integers(0, 86399),
)
def test_every_decision_matches_a_model_of_the_log(
    property_home: tuple[Path, list[Grant]], steps: list[tuple[int, str, int, int, str]], start: int
) -> None:
    template, grants = property_home
    work = Path(tempfile.mkdtemp())
    try:
        home = Home(work / "home")
        shutil.copytree(template, home.root)
        home.audit_path.unlink(missing_ok=True)
        clock = Clock(datetime(2026, 12, 10, tzinfo=UTC).timestamp() + start)
        with mock.patch("time.time", clock):
            gates = [Gate(home, g, load_agent(home, g.agent), g.store_id) for g in grants]
            guards = [BudgetGuard(home, g, clock) for g in grants]
            pools: dict[str, set[str]] = {}
            for g in grants:
                assert g.budget is not None
                assert g.budget.model is not None
                pools.setdefault(g.budget.model.pool, set()).update(g.token.chain)
            for who, tool, dt, chars, reason in steps:
                clock.move(dt)
                g = grants[who]
                assert g.budget is not None
                assert g.budget.model is not None
                expected = reference(
                    home.audit_path, clock.at, g.budget, set(g.token.chain), pools[g.budget.model.pool], tool
                )
                try:
                    got: tuple[Any, ...] = ("ok", guards[who].check(tool).chars_left)
                except OverBudget as e:
                    got = (e.kind,)
                    gates[who].receipt(tool, {"session_id": "s", "error": str(e)}, "OVER_BUDGET")
                else:
                    left = got[1]
                    given_chars = chars if left is None else min(chars, left)
                    gates[who].receipt(tool, {"session_id": "s", "chars": given_chars}, reason)
                assert got == expected
            for guard in guards:
                guard.close()
    finally:
        shutil.rmtree(work, ignore_errors=True)


# The ledger, the oracle and failing closed ---------------------------------------------------------------


def test_refusals_reach_the_ledger_and_every_check_still_passes(
    v2_store_path: Path, tmp_path: Path, clock: Clock
) -> None:
    home = Home(tmp_path / "home")
    grant = _grant(home, v2_store_path, "ledgered", Budget(tools={"find": ToolBudget(calls=1, per="1h")}))
    with Edgewise.open(v2_store_path, grant=grant, home=home) as ew:
        ew.find("query planner")
        for _ in range(2):
            with pytest.raises(EdgewiseOverBudget):
                ew.find("query planner")
    ledger.sync(home, [v2_store_path])
    rows = ledger.query(
        ledger.default_path(home),
        "MATCH (e:Entry {decision: 'RESULT'}) RETURN e.reason AS reason, e.error AS error ORDER BY e.line",
    )
    assert [r["reason"] for r in rows] == ["OK", "OVER_BUDGET", "OVER_BUDGET"]
    assert rows[1]["error"].startswith("This role's budget for find is 1 call per 1h")
    assert ledger.check(home).ok
    assert audit.verify(home.audit_path).ok


def test_an_over_budget_refusal_is_no_oracle(v2_store_path: Path, tmp_path: Path, clock: Clock) -> None:
    home = Home(tmp_path / "home")
    grant = _grant(home, v2_store_path, "probe", Budget(tools={"walk": ToolBudget(calls=1, per="1h")}))
    with Edgewise.open(v2_store_path, grant=grant, home=home) as ew:
        with pytest.raises(EdgewiseError):
            ew.walk("Project:LDR")  # the owner's private project, outside this region
        errors = []
        for node in ("Project:LDR", "Ticket:LDR-13", "Ticket:NOPE-999", "Project:QRY"):
            with pytest.raises(EdgewiseOverBudget) as refused:
                ew.walk(node)
            errors.append(str(refused.value))
    assert len(set(errors)) == 1
    bodies = [
        {k: v for k, v in r.model_dump().items() if k not in ("line", "session_id")}
        for r in _receipts(home)[1:]
    ]
    assert all(b == bodies[0] for b in bodies)


def test_why_is_checked_like_every_other_tool(v2_store_path: Path, tmp_path: Path, clock: Clock) -> None:
    home = Home(tmp_path / "home")
    grant = _grant(home, v2_store_path, "asker", Budget(tools={"why": ToolBudget(calls=1, per="1h")}))
    with Edgewise.open(v2_store_path, grant=grant, home=home) as ew:
        with pytest.raises(EdgewiseError, match="Unknown answer id"):
            ew.why("0" * 16)
        with pytest.raises(EdgewiseOverBudget) as refused:
            ew.why("0" * 16)
    assert str(refused.value) == (
        "This role's budget for why is 1 call per 1h and all are used; "
        "the next call is allowed after 13:30 UTC."
    )
    assert [r.reason for r in _receipts(home)] == ["REFUSED", "OVER_BUDGET"]


def test_an_unreadable_log_refuses(v2_store_path: Path, tmp_path: Path, clock: Clock) -> None:
    home = Home(tmp_path / "home")
    grant = _grant(home, v2_store_path, "closed", FIND_3)
    guard = _guard(home, grant, clock)
    guard.check("find")
    with home.audit_path.open("ab") as fh:  # a line that is not an entry
        fh.write(b"not json\n")
    with pytest.raises(OverBudget) as refused:
        guard.check("find")
    assert refused.value.kind == "unchecked"
    assert str(refused.value) == (
        "This role's budget could not be checked, so the call was refused; try again in a moment."
    )
    guard.close()
    fresh = _guard(home, grant, clock)
    home.audit_path.chmod(0)
    try:
        with pytest.raises(OverBudget, match="could not be checked"):
            fresh.check("find")
    finally:
        home.audit_path.chmod(0o600)
        fresh.close()
    home.audit_path.unlink()
    with pytest.raises(OverBudget, match="could not be checked"):
        BudgetGuard(home, grant, clock).check("find")


# Paths that would serve a grant without the walker ---------------------------------------------------------


def test_a_link_view_refuses_a_budgeted_grant(v2_store_path: Path, tmp_path: Path) -> None:
    from starlette.testclient import TestClient

    from edgewise.mcp_server import Links
    from edgewise.ui_api import METERED_VIEW, build_app

    home = Home(tmp_path / "home")
    grant = _grant(home, v2_store_path, "metered", FIND_3)
    plain = _grant(home, v2_store_path, "plain", None)
    metered = Links(home).add(home.grant_path("metered", "claude", grant.store_id))
    open_link = Links(home).add(home.grant_path("plain", "claude", plain.store_id))
    app = build_app(v2_store_path, home, scope_dir=V2, bench_dir=None)
    with TestClient(app, base_url="http://127.0.0.1") as c:
        for path in ("/api/viewer", "/api/graph", "/api/receipts", "/"):
            r = c.get(f"/v/{metered}{path}")
            assert r.status_code == 403
            assert r.json() == {"error": METERED_VIEW}
        assert c.get(f"/v/{open_link}/api/viewer").status_code == 200
