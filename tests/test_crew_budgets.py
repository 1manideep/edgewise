"""Budgets in a crew: ``edgewise-crew.toml`` asks, the import pins them in each role's token, the org chart
reads them from the verified grants, and ``edgewise crew budgets`` reads them against the receipts.

What is proved here, on world v2:

- a CrewAI crew and an AutoGen team with ``[agents.<name>.budget]`` and ``[models."<llm>"]`` get grants
  that pin exactly those budgets, one pool per crew and llm, and the chart's budget properties are the
  grants';
- every invalid budget is one sentence naming the agent or model and the fix, and nothing is issued;
- a changed, added or removed budget is a planned change, applied only with --yes, and a re-import with
  nothing changed changes nothing;
- an edited budget property in the ledger is written again from the grants;
- walkers spend a tool budget and a model pool until the guard refuses; ``crew budgets`` then reports what
  the guard counts (checked against the guard and a plain recount of the audit log), shows the refusals,
  and names the roles that share the used-up tool; every statement it prints runs as printed;
- each row counts only its own refusals: a tool's those of its calls and hours, a pool's those of the model;
- ``crew drift`` counts the refusals, and the ledger check, the audit chain and the ratchet still pass.
"""

from __future__ import annotations

import json
import re
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from edgewise import crew, ledger
from edgewise.budgets import Budget, BudgetGuard, ModelBudget, OverBudget, ToolBudget, when
from edgewise.cli import app
from edgewise.grants import Gate, Grant, Home, grant_status, load_agent, verify_grant
from edgewise.store import Store
from edgewise.walker import Edgewise, EdgewiseOverBudget
from tests.conftest import ROOT
from tests.test_crew import SCOPES, crew_folder, do_import, mapping_text, q
from tests.test_crew_autogen import autogen_folder, team_mapping

runner = CliRunner()
EXAMPLE = ROOT / "examples" / "crew-org-chart"
NOON = datetime(2026, 12, 10, 12, 30, tzinfo=UTC).timestamp()
SPAN_MS = {"1h": 3_600_000, "1d": 86_400_000}

BUDGETS = """
[agents.chatgpt.budget]
walk = { calls = 5, per = "1h" }

[agents.claude-code.budget]
find = { calls = 10, per = "1h", hours = "08:00-20:00" }
walk = { calls = 3, per = "1h" }

[models."gpt-4o-mini"]
chars = 1000000
calls = 8
per = "1h"

[models."gpt-4o"]
calls = 100
per = "1d"
"""

LLMS = {"chatgpt": "gpt-4o", "claude-code": "gpt-4o-mini", "gemini": "gpt-4o-mini"}


class Clock:
    """``time.time`` for the walkers, the guard, Ratchet's audit entries and the crew commands at once."""

    def __init__(self, at: float) -> None:
        self.at = at

    def __call__(self) -> float:
        return self.at

    def move(self, seconds: float) -> None:
        self.at += seconds


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    c = Clock(NOON)
    monkeypatch.setattr("time.time", c)
    return c


def agents_with_llms(llms: dict[str, str] = LLMS) -> str:
    """The example's config/agents.yaml with an llm for each agent."""
    text = (EXAMPLE / "config" / "agents.yaml").read_text()
    for key, llm in llms.items():
        text = text.replace(f"\n{key}:\n", f"\n{key}:\n  llm: {llm}\n")
    return text


def budget_folder(where: Path, budgets: str = BUDGETS, **changes: str) -> Path:
    return crew_folder(where, mapping=mapping_text(**changes) + budgets, agents=agents_with_llms())


def on_copy(v2_store_path: Path, tmp_path: Path) -> tuple[Path, Home]:
    store = tmp_path / "v2.rl"
    shutil.copyfile(v2_store_path, store)
    return store, Home(tmp_path / "home")


def roles_of(home: Home, crew_name: str = "product-crew") -> dict[str, Grant]:
    rec = crew.load_record(home, crew_name)
    assert rec is not None
    return {key: Grant.load(role["grant_file"]) for key, role in rec["roles"].items()}


def imported(v2_store_path: Path, tmp_path: Path, budgets: str = BUDGETS) -> tuple[Path, Home, Path]:
    store, home = on_copy(v2_store_path, tmp_path)
    folder = budget_folder(tmp_path / "src", budgets)
    do_import(home, store, folder)
    return store, home, folder


def cli(*args: str, input: str | None = None) -> Any:
    return runner.invoke(app, list(args), input=input)


# The import pins what the crew file asks -----------------------------------------------------------------


def test_a_crewai_crew_gets_its_budgets_pinned_in_each_grant(
    clock: Clock, v2_store_path: Path, tmp_path: Path
) -> None:
    _, home, _ = imported(v2_store_path, tmp_path)
    grants = roles_of(home)
    mini = ModelBudget(
        name="gpt-4o-mini", pool="product-crew/gpt-4o-mini", chars=1_000_000, calls=8, per="1h"
    )
    four = ModelBudget(name="gpt-4o", pool="product-crew/gpt-4o", calls=100, per="1d")
    assert grants["chatgpt"].budget == Budget(tools={"walk": ToolBudget(calls=5, per="1h")}, model=four)
    assert grants["claude-code"].budget == Budget(
        tools={
            "find": ToolBudget(calls=10, per="1h", hours="08:00-20:00"),
            "walk": ToolBudget(calls=3, per="1h"),
        },
        model=mini,
    )
    assert grants["gemini"].budget == Budget(model=mini)  # no tool budget, the shared pool only
    assert grants["gemini"].tools == ("find", "answer")  # attenuated, and the pin survives it
    for g in grants.values():
        assert g.budget is not None
        assert g.call_args()["budget"] == g.budget.digest
        verify_grant(home, g)  # the pin and the file agree
        assert grant_status(home, g) == "active"


def _chart_budgets(path: Path) -> tuple[dict[tuple[str, str], dict[str, Any]], dict[str, dict[str, Any]]]:
    tools = {
        (str(r["role"]), str(r["tool"])): {
            k: v for k, v in r["u"].items() if k not in ("grant", "expires", "expires_ms")
        }
        for r in q(
            path,
            "MATCH (r:Role {crew: 'product-crew'})-[u:MAY_USE_TOOL]->(t:Tool) "
            "RETURN r.name AS role, t.name AS tool, u {.*} AS u",
        )
    }
    models = {
        str(r["role"]): {"model": r["model"], **r["u"]}
        for r in q(
            path,
            "MATCH (r:Role {crew: 'product-crew'})-[u:USES_MODEL]->(m:Model) "
            "RETURN r.name AS role, m.name AS model, u {.*} AS u",
        )
        if r["u"]  # a role whose llm has no budget keeps a bare USES_MODEL
    }
    return tools, models


def _want(
    grants: dict[str, Grant],
) -> tuple[dict[tuple[str, str], dict[str, Any]], dict[str, dict[str, Any]]]:
    """What the chart must say, worked out here from the grants alone."""
    tools: dict[tuple[str, str], dict[str, Any]] = {}
    models: dict[str, dict[str, Any]] = {}
    for key, g in grants.items():
        b = g.budget
        for tool in g.tools:
            t = b.tools.get(tool) if b is not None else None
            props: dict[str, Any] = {}
            if t is not None and t.calls is not None:
                props |= {"max_calls": t.calls, "per": t.per, "per_ms": SPAN_MS[str(t.per)]}
            if t is not None and t.hours is not None:
                props["hours"] = t.hours
            tools[(key, tool)] = props
        if b is not None and b.model is not None:
            m = b.model
            models[key] = {"model": m.name, "pool": m.pool, "per": m.per, "per_ms": SPAN_MS[m.per]}
            models[key] |= {"max_calls": m.calls} if m.calls is not None else {}
            models[key] |= {"max_chars": m.chars} if m.chars is not None else {}
    return tools, models


def test_the_chart_reads_the_budgets_from_the_grants(
    clock: Clock, v2_store_path: Path, tmp_path: Path
) -> None:
    _, home, _ = imported(v2_store_path, tmp_path)
    path = crew.chart_path(home)
    assert _chart_budgets(path) == _want(roles_of(home))
    tools, models = _chart_budgets(path)
    assert tools[("claude-code", "walk")] == {"max_calls": 3, "per": "1h", "per_ms": 3_600_000}
    assert tools[("claude-code", "path")] == {}  # an unbudgeted tool keeps only the grant's keys
    assert models["gemini"] == {
        "model": "gpt-4o-mini",
        "pool": "product-crew/gpt-4o-mini",
        "max_calls": 8,
        "max_chars": 1_000_000,
        "per": "1h",
        "per_ms": 3_600_000,
    }
    assert ledger.check(home, path).ok


def test_a_crew_without_budgets_draws_the_chart_it_always_did(
    clock: Clock, v2_store_path: Path, tmp_path: Path
) -> None:
    store, home = on_copy(v2_store_path, tmp_path)
    do_import(home, store, crew_folder(tmp_path / "src", agents=agents_with_llms()))
    for g in roles_of(home).values():
        assert g.budget is None
        assert "budget" not in g.call_args()
        assert "budget" not in json.loads(g.to_json())
    with Store.open(store) as st:
        rec = crew.crews_on(home, st)[0]
        chart = crew.expected(rec, crew.states(home, st, rec))
        assert crew.budget_lines(home, st, [rec]) == []
    assert '"model_budgets"' not in chart.canonical()
    rows = q(crew.chart_path(home), "MATCH ()-[u:USES_MODEL]->() RETURN u {.*} AS u")
    assert rows == [{"u": {}}] * 3
    shown = cli("crew", "show", "--home", str(home.root))
    assert shown.exit_code == 0, shown.output
    assert "Budgets" not in shown.output


def test_an_autogen_team_gets_one_pool_per_model(clock: Clock, v2_store_path: Path, tmp_path: Path) -> None:
    store, home = on_copy(v2_store_path, tmp_path)
    budgets = BUDGETS.replace("[agents.claude-code.budget]", "[agents.claude_code.budget]")
    folder = autogen_folder(tmp_path / "src", mapping=team_mapping() + budgets)
    do_import(home, store, folder)
    grants = roles_of(home)
    assert {k: g.budget.model.pool for k, g in grants.items() if g.budget and g.budget.model} == {
        "chatgpt": "product-crew/gpt-4o",
        "claude_code": "product-crew/gpt-4o-mini",
        "gemini": "product-crew/gpt-4o-mini",
    }
    assert grants["claude_code"].budget is not None
    assert grants["claude_code"].budget.tools["walk"] == ToolBudget(calls=3, per="1h")
    path = crew.chart_path(home)
    tools, models = _chart_budgets(path)
    want_tools, want_models = _want(grants)
    assert (tools, models) == (want_tools, want_models)


# Refusals ------------------------------------------------------------------------------------------------

GEMINI = f'scope = "{SCOPES}/gemini.toml"\nreports_to = "chatgpt"\nexpires = "7d"\ntools = ["find", "answer"]'

REFUSALS = [
    (
        "a tool the role is not granted",
        '[agents.gemini.budget]\nwalk = { calls = 3, per = "1h" }\n',
        r"^\[agents\.gemini\.budget\] in edgewise-crew\.toml budgets the tool 'walk', which the agent "
        r"gemini is not granted: budget one of find, answer\.$",
    ),
    (
        "no calls",
        '[agents.gemini.budget]\nfind = { calls = 0, per = "1h" }\n',
        r"^The budget for find of the agent gemini is not valid \(calls: input should be greater than or "
        r"equal to 1\): fix find in \[agents\.gemini\.budget\]\.$",
    ),
    (
        "calls without a window",
        "[agents.gemini.budget]\nfind = { calls = 3 }\n",
        r"^The budget for find of the agent gemini is not valid \(calls and per come together\): fix find in "
        r"\[agents\.gemini\.budget\]\.$",
    ),
    (
        "a window too short",
        '[agents.gemini.budget]\nfind = { calls = 3, per = "30s" }\n',
        r"^The budget for find of the agent gemini is not valid \(per: '30s' is not a time span like 90m, "
        r"24h or 7d\): fix find",
    ),
    (
        "hours that are not hours",
        '[agents.gemini.budget]\nfind = { hours = "9-17" }\n',
        r"is not valid \(hours: '9-17' is not a window of UTC hours like 09:00-17:00\): fix find",
    ),
    (
        "a setting a budget does not have",
        '[agents.gemini.budget]\nfind = { calls = 3, per = "1h", burst = 2 }\n',
        r"is not valid \(burst is not a budget setting\): fix find in \[agents\.gemini\.budget\]\.$",
    ),
    (
        "calls as text",
        '[agents.gemini.budget]\nfind = { calls = "3", per = "1h" }\n',
        r"is not valid \(calls: input should be a valid integer\): fix find",
    ),
    (
        "an empty budget",
        "[agents.gemini.budget]\n",
        r"^\[agents\.gemini\.budget\] in edgewise-crew\.toml must give a granted tool its budget, like "
        r'find = \{ calls = 40, per = "1h" \}\.$',
    ),
    (
        "a tool budget that is not a table",
        "[agents.gemini.budget]\nfind = 3\n",
        r"^The budget for find in \[agents\.gemini\.budget\] must be a table, like find = \{ calls = 40, "
        r'per = "1h" \}\.$',
    ),
    (
        "a model no role uses",
        '[models."gpt-5"]\ncalls = 10\nper = "1d"\n',
        r'^\[models\."gpt-5"\] in edgewise-crew\.toml is for a model no agent of this crew uses \(they use '
        r"gpt-4o, gpt-4o-mini\): fix the name or remove the table\.$",
    ),
    (
        "a model setting that does not exist",
        '[models."gpt-4o"]\ncalls = 10\nper = "1d"\npool = "shared"\n',
        r'^\[models\."gpt-4o"\] in edgewise-crew\.toml has an unknown setting \'pool\': the settings are '
        r"calls, chars and per\.$",
    ),
    (
        "a model budget with nothing to count",
        '[models."gpt-4o"]\nper = "1d"\n',
        r"^The budget of the model gpt-4o is not valid \(a model budget needs chars, calls or both\): fix "
        r'\[models\."gpt-4o"\] in edgewise-crew\.toml\.$',
    ),
    (
        "a model budget without a window",
        '[models."gpt-4o"]\ncalls = 10\n',
        r"^The budget of the model gpt-4o is not valid \(per: field required\)",
    ),
    (
        "models that are not tables",
        'models = "gpt-4o"\n',
        r'^models in edgewise-crew\.toml must hold one \[models\."<llm>"\] table per model, with chars, '
        r"calls and per\.$",
    ),
]


@pytest.mark.parametrize(("case", "budgets", "sentence"), REFUSALS, ids=[r[0] for r in REFUSALS])
def test_every_invalid_budget_is_one_sentence_and_issues_nothing(
    case: str, budgets: str, sentence: str, v2_store_path: Path, tmp_path: Path
) -> None:
    top = budgets.startswith("models =")  # a top-level key goes before the first table
    text = budgets + mapping_text() if top else mapping_text() + "\n" + budgets
    folder = crew_folder(tmp_path / "src", mapping=text, agents=agents_with_llms())
    home = tmp_path / "home"
    res = cli("crew", "import", str(folder), "--store", str(v2_store_path), "--home", str(home))
    assert res.exit_code == 1, res.output
    message = res.output.strip()
    assert re.search(sentence, message), message
    assert message.count("\n") == 0
    assert message.endswith(".")
    assert "\u2014" not in message
    assert "--" not in message
    assert not (home / "grants").exists()  # refused before anything was issued


def test_a_budget_inside_the_agent_table_is_refused_too(v2_store_path: Path, tmp_path: Path) -> None:
    folder = crew_folder(
        tmp_path / "src", mapping=mapping_text(gemini=GEMINI + "\nbudget = 5"), agents=agents_with_llms()
    )
    res = cli("crew", "import", str(folder), "--store", str(v2_store_path), "--home", str(tmp_path / "home"))
    assert res.exit_code == 1
    assert res.output.strip().startswith(
        "[agents.gemini.budget] in edgewise-crew.toml must give a granted tool"
    )


# The plan ------------------------------------------------------------------------------------------------


def _import(folder: Path, store: Path, home: Home, *more: str) -> Any:
    return cli(
        "crew",
        "import",
        str(folder),
        "--store",
        str(store),
        "--home",
        str(home.root),
        "--config",
        "none",
        *more,
    )


def test_a_budget_change_is_planned_and_applied_only_with_yes(
    clock: Clock, v2_store_path: Path, tmp_path: Path
) -> None:
    store, home, folder = imported(v2_store_path, tmp_path)
    before = roles_of(home)
    again = _import(folder, store, home)
    assert again.exit_code == 0, again.output
    assert "Nothing to change" in again.output
    assert "Budgets, as each grant pins them:" in again.output
    assert (
        "  claude-code: find 10 calls per 1h, 08:00-20:00 UTC; walk 3 calls per 1h; model gpt-4o-mini "
        "(pool product-crew/gpt-4o-mini): 1,000,000 characters and 8 calls per 1h"
    ) in again.output
    assert (
        "  gemini: model gpt-4o-mini (pool product-crew/gpt-4o-mini): 1,000,000 characters and 8 calls per 1h"
        in (again.output)
    )

    # claude-code's walk budget changes, chatgpt's is removed, and gemini's pool changes with the model's.
    edited = BUDGETS.replace("walk = { calls = 3", "walk = { calls = 4").replace("calls = 8", "calls = 9")
    edited = edited.replace('[agents.chatgpt.budget]\nwalk = { calls = 5, per = "1h" }\n', "")
    edited = edited.replace('[models."gpt-4o"]\ncalls = 100\nper = "1d"\n', "")
    folder = budget_folder(tmp_path / "edited", edited)
    res = _import(folder, store, home)
    assert res.exit_code == 0, res.output
    assert re.search(r"chatgpt\s+change\s+its budget was removed", res.output), res.output
    assert re.search(
        r"claude-code\s+change\s+its budget changed to find 10 calls per 1h, 08:00-20:00 UTC, walk 4 calls "
        r"per 1h, model gpt-4o-mini \(pool product-crew/gpt-4o-mini\): 1,000,000 characters and 9 calls "
        r"per 1h",
        res.output,
    ), res.output
    assert re.search(r"gemini\s+change\s+its budget changed to model gpt-4o-mini", res.output), res.output
    assert "Nothing was changed. Run again with --yes to apply this plan." in res.output
    assert {k: g.token_id for k, g in roles_of(home).items()} == {k: g.token_id for k, g in before.items()}

    res = _import(folder, store, home, "--yes")
    assert res.exit_code == 0, res.output
    assert "Issued 3 grants, revoked 3." in res.output
    after = roles_of(home)
    assert after["chatgpt"].budget is None
    assert after["claude-code"].budget is not None
    assert after["claude-code"].budget.tools["walk"].calls == 4
    for key, g in before.items():
        assert crew.grant_status_of(home, g.token_id) == "revoked", key
    assert _chart_budgets(crew.chart_path(home)) == _want(after)

    again = _import(folder, store, home)
    assert "Nothing to change" in again.output

    # A budget added to a role that had none.
    res = _import(budget_folder(tmp_path / "back", BUDGETS), store, home, "--yes")
    assert re.search(r"chatgpt\s+change\s+its budget is now walk 5 calls per 1h, model gpt-4o", res.output)
    assert roles_of(home)["chatgpt"].budget == before["chatgpt"].budget


def test_an_edited_budget_in_the_chart_is_written_again(
    clock: Clock, v2_store_path: Path, tmp_path: Path
) -> None:
    store, home, _ = imported(v2_store_path, tmp_path)
    path = crew.chart_path(home)
    want = _chart_budgets(path)
    with ledger.Ledger.open(path, read_only=False) as db:
        db.run(
            "MATCH (:Role {name: 'claude-code'})-[u:MAY_USE_TOOL]->(:Tool {name: 'walk'}) "
            "SET u.max_calls = 300"
        )
        db.run("MATCH (:Role {name: 'gemini'})-[u:USES_MODEL]->() REMOVE u.max_chars")
        db.run(
            "MATCH (:Role {name: 'chatgpt'})-[u:MAY_USE_TOOL]->(:Tool {name: 'path'}) "
            "SET u.hours = '00:00-23:59'"
        )
    assert _chart_budgets(path) != want
    with Store.open(store) as st:
        done = crew.refresh(home, st, crew.crews_on(home, st))
    assert done.crews == ("product-crew",)
    assert _chart_budgets(path) == want


# Spending the budgets ------------------------------------------------------------------------------------

PLANS = {
    "chatgpt": ("pricing decision for invoices", "Decision", ["CITES"]),
    "claude-code": ("export to CSV fails", "Ticket", ["FIXES"]),
    "gemini": ("how to reset a password", "Doc", None),
}


def one_round(store: Path, home: Home, role: str, clock: Clock, *, walk: bool) -> list[str]:
    """One question as a crew role asks it through its own server: find, then a walk. Returns what
    happened to each call: ok, or the guard's refusal kind."""
    text, label, types = PLANS[role]
    out: list[str] = []
    with Edgewise.open(store, grant=roles_of(home)[role], home=home) as ew:
        s = ew.start()
        try:
            hit = ew.find(text, labels=[label], session=s)
            out.append("ok")
        except EdgewiseOverBudget as e:
            return [e.kind]
        clock.move(60)
        if walk:
            try:
                ew.walk(hit.nodes[0].id, types=types, session=s)
                out.append("ok")
            except EdgewiseOverBudget as e:
                out.append(e.kind)
            clock.move(60)
    return out


def recount(home: Home, now: float, tokens: set[str], tool: str | None, per: int) -> tuple[int, int, int]:
    """Calls, characters and budget refusals in the window, from the audit log alone: no ledger, no Relate.
    A tool's refusals are those of its own budget (calls or hours); a pool's (``tool`` None) are those of
    the model's budget. The sentences are written out here, not taken from budgets.py."""
    said = (
        (f"This role's budget for {tool} is ", f"This role may call {tool} only between ")
        if tool is not None
        else ("This role's budget for its model ",)
    )
    calls = chars = refused = 0
    for line in home.audit_path.read_text().splitlines():
        e = json.loads(line)
        if e["decision"] != "RESULT" or e["token_id"] not in tokens or e["timestamp"] <= now - per:
            continue
        if tool is not None and e["tool_name"] != tool:
            continue
        if e["reason_code"] == "OVER_BUDGET":
            refused += json.loads(e["args_digest"])["error"].startswith(said)
            continue
        calls += 1
        chars += json.loads(e["args_digest"]).get("chars", 0)
    return calls, chars, refused


@pytest.fixture
def spent(clock: Clock, v2_store_path: Path, tmp_path: Path) -> tuple[Path, Home, Clock]:
    """The budgeted crew after work: claude-code uses up walk (3 per hour) and is refused a fourth; gemini
    then takes the gpt-4o-mini pool to its 8 calls and is refused; chatgpt, on its own pool, walks once."""
    store, home, _ = imported(v2_store_path, tmp_path)
    seen = [one_round(store, home, "claude-code", clock, walk=True) for _ in range(4)]
    assert seen == [["ok", "ok"], ["ok", "ok"], ["ok", "ok"], ["ok", "calls"]]
    assert one_round(store, home, "chatgpt", clock, walk=True) == ["ok", "ok"]  # another pool: no effect
    assert one_round(store, home, "gemini", clock, walk=False) == ["ok"]  # the pool's 8th call
    assert one_round(store, home, "gemini", clock, walk=False) == ["model_calls"]
    clock.move(300)
    return store, home, clock


def test_crew_budgets_reports_what_the_guard_counts(spent: tuple[Path, Home, Clock]) -> None:
    store, home, clock = spent
    grants = roles_of(home)
    with Store.open(store) as st:
        found = crew.budgets(home, st, store, crew.crews_on(home, st))
    assert found.now == clock.at
    tools = {(r["role"], r["tool"]): r for r in found.tools}
    assert sorted(tools) == [("chatgpt", "walk"), ("claude-code", "find"), ("claude-code", "walk")]
    for (role, tool), row in tools.items():
        spec = grants[role].budget.tools[tool]  # type: ignore[union-attr]
        calls, _, refused = recount(home, clock.at, set(grants[role].token.chain), tool, 3600)
        assert (row["used"], row["refused"]) == (calls, refused), (role, tool)
        assert row["max_calls"] == spec.calls
        assert row["in_hours"] is True
    assert (tools[("claude-code", "walk")]["used"], tools[("claude-code", "walk")]["refused"]) == (3, 1)
    assert tools[("claude-code", "find")]["used"] == 4
    assert tools[("chatgpt", "walk")]["used"] == 1

    # The guard agrees: claude-code's walk is used up, and frees a call when the ledger says it does.
    with BudgetGuard(home, grants["claude-code"]) as guard:
        with pytest.raises(OverBudget) as refused_walk:
            guard.check("walk")
        assert refused_walk.value.kind == "calls"
        with pytest.raises(OverBudget) as refused_path:
            guard.check("path")  # no budget of its own, but the pool it shares with gemini is used up
        assert refused_path.value.kind == "model_calls"
    walk = tools[("claude-code", "walk")]
    walks = sorted(
        e["timestamp"]
        for e in map(json.loads, home.audit_path.read_text().splitlines())
        if e["tool_name"] == "walk"
        and e["reason_code"] == "OK"
        and e["token_id"] in grants["claude-code"].token.chain
    )
    assert walk["next_ms"] == round(walks[0] * 1000) + 3_600_000
    assert walk["next_ms"] is not None
    assert f"the next call is allowed after {when(walk['next_ms'] / 1000, clock.at)}." in str(
        refused_walk.value
    )

    pools = {r["pool"]: r for r in found.pools}
    assert sorted(pools) == ["product-crew/gpt-4o", "product-crew/gpt-4o-mini"]
    mini = pools["product-crew/gpt-4o-mini"]
    tokens = set(grants["claude-code"].token.chain) | set(grants["gemini"].token.chain)
    calls, chars, refused = recount(home, clock.at, tokens, None, 3600)
    # One refusal is the pool's (gemini's); claude-code's refused walk is its tool's, not the pool's.
    assert (mini["calls"], mini["chars"], mini["refused"]) == (calls, chars, refused) == (8, chars, 1)
    assert chars > 0
    assert mini["roles"] == ["claude-code", "gemini"]
    assert (mini["max_calls"], mini["max_chars"], mini["per"]) == (8, 1_000_000, "1h")
    four = pools["product-crew/gpt-4o"]
    assert (four["calls"], four["refused"]) == (2, 0)

    with BudgetGuard(home, grants["gemini"]) as guard, pytest.raises(OverBudget) as pool_used:
        guard.check("find")
    assert pool_used.value.kind == "model_calls"
    with BudgetGuard(home, grants["chatgpt"]) as guard:
        assert guard.check("find").chars_left is None  # its own pool has calls left and no character limit

    assert [(r["role"], r["tool"], r["shared_with"]) for r in found.shared] == [
        ("claude-code", "walk", ["chatgpt"])  # gemini is not granted walk
    ]


KINDS = """
[agents.chatgpt.budget]
find = { calls = 5, per = "1h" }

[agents.claude-code.budget]
find = { calls = 10, per = "1h", hours = "12:40-20:00" }
walk = { calls = 1, per = "1h" }

[models."gpt-4o-mini"]
chars = 1000000
per = "1h"

[models."gpt-4o"]
calls = 1
per = "1h"
"""


def test_each_row_counts_only_its_own_refusals(clock: Clock, v2_store_path: Path, tmp_path: Path) -> None:
    store, home, _ = imported(v2_store_path, tmp_path, KINDS)
    # hours: at 12:30 claude-code's find is outside its 12:40-20:00.
    assert one_round(store, home, "claude-code", clock, walk=False) == ["hours"]
    clock.move(600)
    # calls: its second walk in the hour.
    assert one_round(store, home, "claude-code", clock, walk=True) == ["ok", "ok"]
    assert one_round(store, home, "claude-code", clock, walk=True) == ["ok", "calls"]
    # model_calls: chatgpt's second find is refused by its pool, not by its find budget (5 per hour).
    assert one_round(store, home, "chatgpt", clock, walk=False) == ["ok"]
    assert one_round(store, home, "chatgpt", clock, walk=False) == ["model_calls"]
    # model_chars: gemini spends the rest of the gpt-4o-mini pool, written as a gate writes any receipt,
    # and its next find is refused.
    gemini = roles_of(home)["gemini"]
    with BudgetGuard(home, gemini) as guard:
        left = guard.check("find").chars_left
    assert left is not None
    assert left > 0
    Gate(home, gemini, load_agent(home, gemini.agent), gemini.store_id).receipt(
        "find", {"session_id": "s", "chars": left}, "OK"
    )
    assert one_round(store, home, "gemini", clock, walk=False) == ["model_chars"]

    with Store.open(store) as st:
        found = crew.budgets(home, st, store, crew.crews_on(home, st))
    tools = {(r["role"], r["tool"]): r["refused"] for r in found.tools}
    assert tools == {("chatgpt", "find"): 0, ("claude-code", "find"): 1, ("claude-code", "walk"): 1}
    pools = {r["pool"]: r["refused"] for r in found.pools}
    assert pools == {"product-crew/gpt-4o": 1, "product-crew/gpt-4o-mini": 1}
    grants = roles_of(home)
    for (role, tool), refused in tools.items():
        assert recount(home, clock.at, set(grants[role].token.chain), tool, 3600)[2] == refused, (role, tool)
    for pool, roles in (
        ("product-crew/gpt-4o", ["chatgpt"]),
        ("product-crew/gpt-4o-mini", ["claude-code", "gemini"]),
    ):
        tokens = {t for r in roles for t in grants[r].token.chain}
        assert recount(home, clock.at, tokens, None, 3600)[2] == pools[pool], pool


def test_the_window_frees_the_calls_and_the_report_follows(spent: tuple[Path, Home, Clock]) -> None:
    store, home, clock = spent
    clock.move(3600)
    with Store.open(store) as st:
        found = crew.budgets(home, st, store, crew.crews_on(home, st))
        later = crew.budgets(
            home,
            st,
            store,
            crew.crews_on(home, st),
            now=datetime(2026, 12, 10, 21, 0, tzinfo=UTC).timestamp(),
        )
    assert all(r["used"] == 0 and r["next_ms"] is None for r in found.tools)
    assert found.shared == ()
    assert {r["pool"]: r["calls"] for r in found.pools} == {
        "product-crew/gpt-4o": 2,  # a day's window: chatgpt's find and walk still count
        "product-crew/gpt-4o-mini": 0,
    }
    assert one_round(store, home, "claude-code", clock, walk=True) == ["ok", "ok"]
    closed = {(r["role"], r["tool"]): r["in_hours"] for r in later.tools}
    assert closed == {
        ("chatgpt", "walk"): True,
        ("claude-code", "find"): False,
        ("claude-code", "walk"): True,
    }


def test_the_cli_prints_the_budgets_and_the_cypher_it_ran(spent: tuple[Path, Home, Clock]) -> None:
    _, home, clock = spent
    res = cli("crew", "budgets", "--home", str(home.root))
    assert res.exit_code == 0, res.output
    out = res.output
    stamp = datetime.fromtimestamp(clock.at, UTC).strftime("%Y-%m-%d %H:%M UTC")
    assert f"Budgets against the receipts, in each window that ends now ({stamp}):" in out
    assert re.search(r"claude-code\s+walk\s+3 per 1h\s+3 of 3\s+\d\d:\d\d UTC\s+-\s+1\n", out), out
    assert re.search(r"claude-code\s+find\s+10 per 1h, 08:00-20:00 UTC\s+4 of 10\s+now\s+open\s+0\n", out), (
        out
    )
    assert re.search(
        r"product-crew/gpt-4o-mini\s+claude-code, gemini\s+8 of 8\s+[\d,]+ of 1,000,000\s+1h\s+1\n", out
    )
    assert re.search(r"claude-code used up walk \(3 of 3 calls per 1h\); also granted walk: chatgpt\.", out)
    blocks = re.findall(r"Cypher \(ledger\):\n((?:  .*\n?)+)", out)
    assert len(blocks) == 3
    for body in blocks:
        text = "\n".join(line[2:] for line in body.rstrip("\n").split("\n"))
        assert "$" not in text
        ledger.query(crew.chart_path(home), text)
    print(out)  # the report quotes this run


def test_every_budget_statement_runs_as_printed(spent: tuple[Path, Home, Clock]) -> None:
    store, home, clock = spent
    with Store.open(store) as st:
        found = crew.budgets(home, st, store, crew.crews_on(home, st))
    params = crew.budget_params(["product-crew"], clock.at)
    assert [s.text for s in found.statements] == [
        crew.inline(t, params) for t in (crew.BUDGET_TOOLS, crew.BUDGET_MODELS, crew.SHARED_OVER_BUDGET)
    ]
    path = crew.chart_path(home)
    for statement, rows in zip(found.statements, (found.tools, found.pools, found.shared), strict=True):
        assert statement.graph == "ledger"
        assert "$" not in statement.text
        assert ledger.query(path, statement.text) == list(rows)
        via_cli = cli("ledger", "query", statement.text, "--home", str(home.root))
        assert via_cli.exit_code == 0, via_cli.output


def test_drift_counts_the_refusals_and_the_ledger_stays_whole(spent: tuple[Path, Home, Clock]) -> None:
    store, home, _ = spent
    with Store.open(store) as st:
        d = crew.drift(home, st, store, crew.crews_on(home, st))
    rows = {r.role: r.row for r in d.roles}
    assert rows["claude-code"]["refused"] == 1
    assert rows["gemini"]["refused"] == 1
    assert rows["claude-code"]["calls"] == 8  # 7 that ran and the refused walk: every step it asked for
    refusals = q(
        crew.chart_path(home),
        "MATCH (x:Entry {reason: 'OVER_BUDGET'}) RETURN x.tool AS tool, x.agent AS agent ORDER BY agent",
    )
    assert refusals == [{"tool": "walk", "agent": "claude-code"}, {"tool": "find", "agent": "gemini"}]
    assert ledger.check(home).ok
    verified = cli("audit", "verify", "--home", str(home.root))
    assert verified.exit_code == 0, verified.output
    drift = cli("crew", "drift", "--home", str(home.root))
    assert drift.exit_code == 0, drift.output
    ratchet = cli(
        "ratchet", "--agent", "claude-code", "--store", str(store), "--home", str(home.root), input="n\n"
    )
    assert ratchet.exit_code == 0, ratchet.output


def test_a_crew_without_budgets_says_so(clock: Clock, v2_store_path: Path, tmp_path: Path) -> None:
    store, home = on_copy(v2_store_path, tmp_path)
    do_import(home, store, crew_folder(tmp_path / "src"))
    res = cli("crew", "budgets", "--home", str(home.root))
    assert res.exit_code == 0, res.output
    assert res.output.startswith(
        'No role has a budget: add [agents.<name>.budget] or [models."<llm>"] to edgewise-crew.toml and '
        "import again."
    )
