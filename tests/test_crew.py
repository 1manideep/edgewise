"""The crew org chart: ``edgewise crew import`` and the owner's questions over it.

What is proved here, on world v2 (hashed vectors, the bench's world):

- an import gives each role its own identity and grant, and draws the org chart from the signed grants;
- a re-import is idempotent, shows its plan, and changes nothing without --yes; every refusal is one
  sentence naming the agent and the fix;
- the org chart shares the ledger without changing what ``ledger check`` and ``edgewise ratchet`` read,
  and any mix of the two is refused;
- the chart heals itself from the grants when it is edited or a grant changes;
- ``crew can`` is the gate's answer, ``crew who-can-read`` is who-can-see's, ``crew drift`` is the
  ratchet's, and every printed statement runs as printed;
- nothing new is reachable over MCP, and hidden still looks like missing to an agent.

Random triples and every node of the world are in test_crew_props.py.
"""

from __future__ import annotations

import asyncio
import json
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from edgewise import crew, ledger, ratchet, region
from edgewise.cli import app
from edgewise.grants import TOOLS, Grant, Home, grant_status, load_agent, revoke
from edgewise.scope import Scope, compile_scope
from edgewise.store import Store
from edgewise.walker import Edgewise, EdgewiseDenied, EdgewiseError, EdgewiseUnavailable
from tests.conftest import ROOT

runner = CliRunner()
EXAMPLE = ROOT / "examples" / "crew-org-chart"
SCOPES = ROOT / "scopes" / "v2"


# A crew folder, and a crew that has been at work ------------------------------------------------------------


def mapping_text(**changes: str) -> str:
    """The example's mapping with its scope paths made absolute (the folder is copied away from the repo),
    and a table replaced or added per keyword (``claude-code="...toml body..."``)."""
    text = (EXAMPLE / crew.MAPPING).read_text().replace("../../scopes/v2/", f"{SCOPES}/")
    for key, body in changes.items():
        table = re.compile(rf"\[agents\.{key}\]\n(?:[^\[\n].*\n|\n)*")
        block = f"[agents.{key}]\n{body.strip()}\n\n" if body else ""
        text = table.sub(block, text) if table.search(text) else text + "\n" + block
    return text


def crew_folder(
    where: Path, *, mapping: str | None = None, agents: str | None = None, tasks: str | None = None
) -> Path:
    folder = where / "crew"
    (folder / "config").mkdir(parents=True, exist_ok=True)
    (folder / crew.MAPPING).write_text(mapping if mapping is not None else mapping_text())
    agents_text = agents if agents is not None else (EXAMPLE / "config" / "agents.yaml").read_text()
    (folder / "config" / "agents.yaml").write_text(agents_text)
    tasks_text = tasks if tasks is not None else (EXAMPLE / "config" / "tasks.yaml").read_text()
    if tasks_text:
        (folder / "config" / "tasks.yaml").write_text(tasks_text)
    return folder


def do_import(home: Home, store_path: Path, folder: Path, *, yes: bool = False) -> crew.Plan:
    spec = crew.read_crew(folder)
    with Store.open(store_path) as st:
        plan = crew.plan(home, spec, st)
    if plan.changes and (yes or not plan.needs_yes):
        crew.apply(home, store_path, plan)
    if crew.records(home):
        with Store.open(store_path) as st:
            crew.refresh(home, st, crew.crews_on(home, st))
    return plan


def record(home: Home) -> dict[str, Any]:
    rec = crew.load_record(home, "product-crew")
    assert rec is not None
    return rec


def grant_of(home: Home, role: str) -> Grant:
    return Grant.load(record(home)["roles"][role]["grant_file"])


def scripted_walks(store_path: Path, home: Home) -> None:
    """What the example's walks.py does over MCP, through the walker directly: chatgpt and claude-code find,
    walk and answer; gemini finds, tries a walk its grant does not allow (the gate refuses it), and
    answers."""
    plans = {
        "chatgpt": ("pricing decision for invoices", "Decision", ["CITES"]),
        "claude-code": ("export to CSV fails", "Ticket", ["FIXES"]),
        "gemini": ("how to reset a password", "Doc", None),
    }
    for role, (text, label, types) in plans.items():
        with Edgewise.open(store_path, grant=grant_of(home, role), home=home) as ew:
            s = ew.start()
            hit = ew.find(text, labels=[label], session=s)
            first = hit.nodes[0].id
            if types is None:
                with pytest.raises(EdgewiseDenied):
                    ew.walk(first, session=s)
            else:
                ew.walk(first, types=types, session=s)
            ew.answer(f"{role} found {first}.", [first], session=s)


@dataclass
class Crewed:
    home: Home
    store: Path
    folder: Path

    @property
    def chart(self) -> Path:
        return crew.chart_path(self.home)

    def recs(self, st: Store) -> list[dict[str, Any]]:
        return crew.crews_on(self.home, st)


@pytest.fixture(scope="module")
def crewed(v2_store_path: Path, tmp_path_factory: pytest.TempPathFactory) -> Crewed:
    """The example crew imported on world v2, after one scripted walk per role, the ledger synced."""
    where = tmp_path_factory.mktemp("crewed")
    home = Home(where / "home")
    folder = crew_folder(where)
    plan = do_import(home, v2_store_path, folder)
    assert plan.first
    assert not plan.needs_yes
    scripted_walks(v2_store_path, home)
    ledger.sync(home, [v2_store_path])
    return Crewed(home, v2_store_path, folder)


@pytest.fixture
def fresh(v2_store_path: Path, tmp_path: Path) -> Crewed:
    """A crew of its own to change: its own home and store copy."""
    store = tmp_path / "v2.rl"
    shutil.copyfile(v2_store_path, store)
    home = Home(tmp_path / "home")
    folder = crew_folder(tmp_path)
    do_import(home, store, folder)
    return Crewed(home, store, folder)


def q(path: Path, cypher: str) -> list[dict[str, Any]]:
    return ledger.query(path, cypher)


# Import ------------------------------------------------------------------------------------------------


def test_import_gives_each_role_its_own_identity_and_grant(crewed: Crewed) -> None:
    rec = record(crewed.home)
    assert sorted(rec["roles"]) == ["chatgpt", "claude-code", "gemini"]
    for key, role in rec["roles"].items():
        g = Grant.load(role["grant_file"])
        assert g.agent == key
        assert g.scope_id == key
        assert grant_status(crewed.home, g) == "active"
        assert load_agent(crewed.home, key).uri.startswith(f"ratchet://{key}/")
        assert Scope.from_toml(g.scope_toml) == Scope.load(SCOPES / f"{key}.toml")
    assert grant_of(crewed.home, "gemini").tools == ("find", "answer")  # the signed caveat, not the mapping
    assert grant_of(crewed.home, "claude-code").tools == TOOLS
    days = (grant_of(crewed.home, "gemini").expires_at - ratchet.now().timestamp()) / 86400
    assert 27.9 < days <= 28.0


def test_the_org_chart_says_what_the_grants_enforce(crewed: Crewed) -> None:
    with Store.open(crewed.store) as st:
        states = {s.key: s for s in crew.states(crewed.home, st, record(crewed.home))}
        schema = st.schema
    rows = q(
        crewed.chart,
        "MATCH (c:Crew {name: 'product-crew'})<-[:IN_CREW]-(r:Role)-[g:MAY_READ_DATA]->(d:Data) "
        "RETURN r.name AS role, r.grant AS grant, r.tokens AS tokens, r.status AS status, r.tasks AS tasks, "
        "g {.*} AS g, d {.*} AS d, "
        "COLLECT { MATCH (r)-[u:MAY_USE_TOOL]->(t:Tool) RETURN t.name ORDER BY t.name } AS tools, "
        "COLLECT { MATCH (r)-[:REPORTS_TO]->(b:Role) RETURN b.name } AS boss, "
        "COLLECT { MATCH (r)-[:SUPERVISES]->(b:Role) RETURN b.name ORDER BY b.name } AS team ORDER BY role",
    )
    assert [r["role"] for r in rows] == ["chatgpt", "claude-code", "gemini"]
    for r in rows:
        s = states[r["role"]]
        assert s.grant is not None
        assert s.scope is not None
        assert s.region is not None
        assert r["grant"] == s.grant.token_id
        assert r["tokens"] == list(s.grant.token.chain)
        assert r["status"] == "active"
        assert sorted(r["tools"]) == sorted(s.grant.tools)
        limits = compile_scope(s.grant.scope(), schema).limits
        assert r["g"]["max_items_per_session"] == limits.max_items_per_session
        assert r["g"]["max_chars_per_session"] == limits.max_chars_per_session
        assert r["g"]["max_hops_per_session"] == limits.max_hops_per_session
        assert r["g"]["max_items_per_call"] == limits.max_items_per_call
        assert r["g"]["expires_ms"] == round(s.grant.expires_at * 1000)
        assert r["g"]["scope_digest"] == s.grant.scope_digest
        assert r["d"]["region"] == s.region.id
        assert r["d"]["members"] == len(s.served)
        assert r["d"]["members_digest"] == s.region.members_digest
        assert r["d"]["labels"] == sorted(s.scope.labels)
    by = {r["role"]: r for r in rows}
    assert by["claude-code"]["boss"] == ["chatgpt"]
    assert by["gemini"]["boss"] == ["chatgpt"]
    assert by["chatgpt"]["boss"] == []
    assert by["chatgpt"]["team"] == ["claude-code", "gemini"]
    assert by["claude-code"]["tasks"] == ["verify_fixes"]
    # No llm is named in agents.yaml, so no Model node: nothing is invented.
    assert q(crewed.chart, "MATCH (m:Model) RETURN count(m) AS n") == [{"n": 0}]


def test_reimport_is_idempotent(crewed: Crewed) -> None:
    before = {k: v["issued"] for k, v in record(crewed.home)["roles"].items()}
    chart = crewed.chart.read_bytes()
    spec = crew.read_crew(crewed.folder)
    with Store.open(crewed.store) as st:
        plan = crew.plan(crewed.home, spec, st)
        again = crew.refresh(crewed.home, st, crewed.recs(st))
    assert [s.action for s in plan.steps] == ["keep", "keep", "keep"]
    assert not plan.changes
    assert not plan.needs_yes
    assert again.crews == ()  # read back, compared, nothing to write
    assert crewed.chart.read_bytes() == chart
    assert {k: v["issued"] for k, v in record(crewed.home)["roles"].items()} == before


def test_cli_import_prints_the_plan_the_chart_and_both_configs(v2_store_path: Path, tmp_path: Path) -> None:
    store = tmp_path / "v2.rl"
    shutil.copyfile(v2_store_path, store)
    folder = crew_folder(tmp_path)
    home = tmp_path / "home"
    res = runner.invoke(app, ["crew", "import", str(folder), "--store", str(store), "--home", str(home)])
    assert res.exit_code == 0, res.output
    out = res.output
    assert "product-crew: a crewai crew of 3 agents" in out
    assert re.search(r"chatgpt\s+add\s+new", out)
    assert "Issued 3 grants, revoked 0." in out
    assert "CrewAI, claude-code (crewai_tools.MCPServerAdapter over stdio)" in out
    assert "LangGraph, gemini (langchain_mcp_adapters.MultiServerMCPClient over stdio)" in out
    assert "Cypher (ledger):" in out
    again = runner.invoke(
        app, ["crew", "import", str(folder), "--store", str(store), "--home", str(home), "--config", "none"]
    )
    assert again.exit_code == 0
    assert "Nothing to change" in again.output
    assert "CrewAI," not in again.output


# The plan, and --yes --------------------------------------------------------------------------------------


def test_a_changed_crew_is_planned_and_applied_only_with_yes(fresh: Crewed) -> None:
    old = record(fresh.home)["roles"]
    revoked_before = fresh.home.revoked_path.read_bytes() if fresh.home.revoked_path.exists() else b""
    agents = (EXAMPLE / "config" / "agents.yaml").read_text()
    agents = agents[: agents.index("gemini:")]  # gemini leaves the crew
    tasks = (EXAMPLE / "config" / "tasks.yaml").read_text()
    tasks = tasks[: tasks.index("draft_help_answer:")]
    mapping = mapping_text(
        gemini="",
        # fewer tools: a new grant
        **{"claude-code": f'scope = "{SCOPES}/claude-code.toml"\ntools = ["find", "walk", "answer"]'},
        chatgpt=f'scope = "{SCOPES}/chatgpt.toml"\nreports_to = "claude-code"',  # only the chart changes
    )
    folder = crew_folder(fresh.store.parent / "edited", mapping=mapping, agents=agents, tasks=tasks)
    res = runner.invoke(
        app, ["crew", "import", str(folder), "--store", str(fresh.store), "--home", str(fresh.home.root)]
    )
    assert res.exit_code == 0, res.output
    assert re.search(r"chatgpt\s+change\s+its reports_to changed", res.output)
    assert re.search(r"claude-code\s+change\s+its tools changed to find, walk, answer", res.output)
    assert re.search(r"gemini\s+remove\s+no longer in the crew", res.output)
    assert "Nothing was changed. Run again with --yes to apply this plan." in res.output
    assert (
        "--yes also revokes the grant claude-code holds now and issues the new one; "
        "revokes the grant of gemini, who left the crew." in res.output
    )
    assert record(fresh.home)["roles"] == old  # nothing changed
    now = fresh.home.revoked_path.read_bytes() if fresh.home.revoked_path.exists() else b""
    assert now == revoked_before
    res = runner.invoke(
        app,
        ["crew", "import", str(folder), "--store", str(fresh.store), "--home", str(fresh.home.root), "--yes"],
    )
    assert res.exit_code == 0, res.output
    assert (
        "Issued 1 grant, revoked 2." in res.output
    )  # claude-code's new grant; claude-code's old one and gemini's
    roles = record(fresh.home)["roles"]
    assert sorted(roles) == ["chatgpt", "claude-code"]
    assert roles["chatgpt"]["issued"] == old["chatgpt"]["issued"]  # the chart changed, the grant did not
    assert Grant.load(roles["claude-code"]["grant_file"]).tools == ("find", "walk", "answer")
    for key in ("claude-code", "gemini"):
        assert crew.grant_status_of(fresh.home, old[key]["issued"]) == "revoked"
    rows = q(
        crew.chart_path(fresh.home),
        "MATCH (r:Role {crew: 'product-crew'}) "
        "RETURN r.name AS role, COLLECT { MATCH (r)-[:REPORTS_TO]->(b) RETURN b.name } AS boss ORDER BY role",
    )
    assert rows == [{"role": "chatgpt", "boss": ["claude-code"]}, {"role": "claude-code", "boss": []}]


def test_a_new_role_on_a_first_import_never_takes_a_live_grant_silently(
    fresh: Crewed, tmp_path: Path
) -> None:
    other = crew_folder(tmp_path / "other", mapping=mapping_text().replace("product-crew", "night-crew"))
    with pytest.raises(
        crew.CrewError, match=r"belongs to the crew product-crew: give the agent chatgpt its own"
    ):
        do_import(fresh.home, fresh.store, other)


def test_a_first_import_over_a_grant_it_did_not_issue_asks_for_yes(
    v2_store_path: Path, tmp_path: Path
) -> None:
    store = tmp_path / "v2.rl"
    shutil.copyfile(v2_store_path, store)
    home = Home(tmp_path / "home")
    from edgewise.grants import grant_for_store

    held = grant_for_store(
        home, store, agent="claude-code", scope_path=SCOPES / "claude-code.toml", ttl_seconds=3600
    )
    plan = do_import(home, store, crew_folder(tmp_path))
    assert plan.first
    assert plan.needs_yes
    assert any(s.takes_over and s.revokes == held.token_id for s in plan.steps)
    assert crew.load_record(home, "product-crew") is None  # nothing applied without --yes
    assert grant_status(home, held) == "active"
    do_import(home, store, crew_folder(tmp_path), yes=True)
    assert grant_status(home, held) == "revoked"


def test_a_narrowed_grant_counts_as_unchanged(fresh: Crewed) -> None:
    """``edgewise ratchet`` narrows a role's grant in place; a re-import must not undo it."""
    scripted_walks(fresh.store, fresh.home)
    res = runner.invoke(
        app,
        [
            "ratchet",
            "--agent",
            "claude-code",
            "--store",
            str(fresh.store),
            "--home",
            str(fresh.home.root),
            "--yes",
        ],
    )
    assert res.exit_code == 0, res.output
    narrowed = grant_of(fresh.home, "claude-code")
    assert len(narrowed.bindings) == 2
    plan = do_import(fresh.home, fresh.store, fresh.folder)
    assert [s.action for s in plan.steps] == ["keep", "keep", "keep"]
    assert grant_of(fresh.home, "claude-code").token_id == narrowed.token_id
    with Store.open(fresh.store) as st:
        claude_code = next(
            s for s in crew.states(fresh.home, st, record(fresh.home)) if s.key == "claude-code"
        )
    row = q(
        crew.chart_path(fresh.home),
        "MATCH (:Role {name: 'claude-code'})-[g:MAY_READ_DATA]->(d:Data) "
        "RETURN d.members AS members, g.scope_digest AS digest, d.region AS region",
    )
    assert row == [
        {"members": len(claude_code.served), "digest": narrowed.scope_digest, "region": narrowed.region_id}
    ]


# Refusals: one sentence, the agent and the fix ----------------------------------------------------------

AGENTS = (EXAMPLE / "config" / "agents.yaml").read_text()

REFUSALS: list[tuple[str, dict[str, Any], str]] = [
    (
        "no mapping",
        {"mapping": ""},
        r"has no edgewise-crew\.toml: add one that names each agent's scope file",
    ),
    (
        "agent with no mapping",
        {"mapping": mapping_text(gemini="")},
        r"The agent gemini in config/agents\.yaml has no \[agents\.gemini\] table in edgewise-crew\.toml: "
        r"add one",
    ),
    (
        "mapping for an unknown agent",
        {"mapping": mapping_text(ivy=f'scope = "{SCOPES}/gemini.toml"')},
        r"\[agents\.ivy\] in edgewise-crew\.toml names no agent of config/agents\.yaml: remove it or add ivy",
    ),
    (
        "missing scope file",
        {"mapping": mapping_text(gemini='scope = "nowhere/gemini.toml"')},
        r"The scope file nowhere/gemini\.toml for the agent gemini does not exist: "
        r"fix scope in \[agents\.gemini\]",
    ),
    (
        "no scope",
        {"mapping": mapping_text(gemini='reports_to = "chatgpt"')},
        r"\[agents\.gemini\] in edgewise-crew\.toml has no scope: add scope = ",
    ),
    (
        "invalid scope",
        {"mapping": mapping_text(gemini=f'scope = "{ROOT}/pyproject.toml"')},
        r"for the agent gemini is not a valid scope \(.*\): fix the file",
    ),
    (
        "scope that does not fit the store",
        {"mapping": mapping_text(gemini=f'scope = "{ROOT}/scopes/relate/contributor.toml"')},
        r"The scope contributor of the agent gemini does not fit this store \(.*\): "
        r"fix contributor\.toml or import the crew on the store it was written for\.",
    ),
    (
        "reports to a stranger",
        {"mapping": mapping_text(gemini=f'scope = "{SCOPES}/gemini.toml"\nreports_to = "boss"')},
        r"The agent gemini reports to boss, which is not an agent of this crew: "
        r"fix reports_to in \[agents\.gemini\]",
    ),
    (
        "reports in a circle",
        {"mapping": mapping_text(chatgpt=f'scope = "{SCOPES}/chatgpt.toml"\nreports_to = "claude-code"')},
        r"The agents chatgpt -> claude-code -> chatgpt report to each other in a circle: "
        r"break it in edgewise-crew\.toml",
    ),
    (
        "bad agent name",
        {"mapping": mapping_text(gemini=f'scope = "{SCOPES}/gemini.toml"\nagent = "Gemini!"')},
        r"'Gemini!' is not a valid Edgewise agent name for gemini .*: set agent = in \[agents\.gemini\]",
    ),
    (
        "two roles, one grant",
        {"mapping": mapping_text(gemini=f'scope = "{SCOPES}/claude-code.toml"\nagent = "claude-code"')},
        r"The agents claude-code and gemini would share one grant \(claude-code on scope claude-code\): "
        r"give one of them its own",
    ),
    (
        "bad lifetime",
        {"mapping": mapping_text(gemini=f'scope = "{SCOPES}/gemini.toml"\nexpires = "forever"')},
        r"The lifetime 'forever' in \[agents\.gemini\] is not a time span like 30d, 12h or 90m",
    ),
    (
        "a tool a crew cannot hold",
        {"mapping": mapping_text(gemini=f'scope = "{SCOPES}/gemini.toml"\ntools = ["find", "remember"]')},
        r"The agent gemini asks for the tool 'remember', which a crew role cannot be granted: choose from",
    ),
    (
        "a task for a stranger",
        {"tasks": "audit:\n  description: x\n  expected_output: y\n  agent: ivy\n"},
        r"The task audit in config/tasks\.yaml names the agent ivy, which config/agents\.yaml does not have",
    ),
    (
        "unknown setting",
        {"mapping": mapping_text(gemini=f'scope = "{SCOPES}/gemini.toml"\nllm = "x"')},
        r"\[agents\.gemini\] in edgewise-crew\.toml has an unknown setting 'llm': the settings are",
    ),
    (
        "bad framework",
        {"mapping": mapping_text().replace('framework = "crewai"', 'framework = "dspy"')},
        r"framework in edgewise-crew\.toml must be crewai, langgraph or autogen, not 'dspy'",
    ),
]


@pytest.mark.parametrize(("case", "files", "sentence"), REFUSALS, ids=[r[0] for r in REFUSALS])
def test_every_refusal_is_one_sentence_naming_the_fix(
    case: str, files: dict[str, Any], sentence: str, v2_store_path: Path, tmp_path: Path
) -> None:
    folder = crew_folder(tmp_path, **{k: v for k, v in files.items() if k != "mapping"})
    if "mapping" in files:
        if files["mapping"]:
            (folder / crew.MAPPING).write_text(files["mapping"])
        else:
            (folder / crew.MAPPING).unlink()
    home = tmp_path / "home"
    res = runner.invoke(
        app, ["crew", "import", str(folder), "--store", str(v2_store_path), "--home", str(home)]
    )
    assert res.exit_code == 1
    message = res.output.strip()
    assert re.search(sentence, message), message
    assert message.count("\n") == 0
    assert message.endswith(".")  # one sentence on one line
    assert not (home / "grants").exists()  # refused before anything was issued


def test_a_crew_stays_on_its_store(fresh: Crewed, tmp_path: Path) -> None:
    from tests.conftest import v2_schema

    other = tmp_path / "other.rl"
    from edgewise import HashEmbedder
    from edgewise.demo.generate_v2 import build_world
    from edgewise.graphio import write_store

    write_store(build_world(7).workspace, other, v2_schema(), HashEmbedder(64))
    with pytest.raises(
        crew.CrewError, match=r"The crew product-crew was imported on store .*, not .*: import it"
    ):
        do_import(fresh.home, other, fresh.folder)


def test_a_langgraph_crew_needs_no_agents_yaml_and_names_its_llm(v2_store_path: Path, tmp_path: Path) -> None:
    folder = tmp_path / "lg"
    folder.mkdir()
    (folder / crew.MAPPING).write_text(
        'crew = "graph-crew"\nframework = "langgraph"\n\n'
        f'[[agents]]\nname = "triage"\nscope = "{SCOPES}/claude-code.toml"\nagent = "triage"\n'
        'role = "Triage"\ngoal = "Route tickets"\nllm = "anthropic:claude-sonnet"\n\n'
        f'[[agents]]\nname = "lead"\nscope = "{SCOPES}/chatgpt.toml"\nagent = "lead"\n'
    )
    store = tmp_path / "v2.rl"
    shutil.copyfile(v2_store_path, store)
    home = Home(tmp_path / "home")
    do_import(home, store, folder)
    rows = q(
        crew.chart_path(home),
        "MATCH (c:Crew {name: 'graph-crew'})<-[:IN_CREW]-(r:Role) "
        "OPTIONAL MATCH (r)-[:USES_MODEL]->(m:Model) "
        "RETURN c.framework AS fw, r.name AS role, r.goal AS goal, m.name AS llm ORDER BY role",
    )
    assert rows == [
        {"fw": "langgraph", "role": "lead", "goal": "", "llm": None},
        {"fw": "langgraph", "role": "triage", "goal": "Route tickets", "llm": "anthropic:claude-sonnet"},
    ]


def json_first(folder: Path, *, extra_agent_files: bool = False) -> Path:
    """The example crew as ``crewai create crew`` lays a crew out now: ``crew.jsonc`` and one
    ``agents/<name>.jsonc`` per agent, with comments, trailing commas and a URL in a string."""
    import yaml  # type: ignore[import-untyped]

    agents = yaml.safe_load((EXAMPLE / "config" / "agents.yaml").read_text())
    tasks = yaml.safe_load((EXAMPLE / "config" / "tasks.yaml").read_text())
    (folder / "agents").mkdir(parents=True)
    for key, body in agents.items():
        fields = "".join(f"  {json.dumps(k)}: {json.dumps(' '.join(v.split()))},\n" for k, v in body.items())
        (folder / "agents" / f"{key}.jsonc").write_text(
            f"// {key}, written for crewai run\n{{\n{fields}  /* see https://docs.crewai.com\n */\n}}\n"
        )
    listed = ",\n".join(
        f'    {{"name": {json.dumps(name)}, "description": "// not a comment", '
        f'"agent": {json.dumps(b["agent"])},}}'
        for name, b in tasks.items()
    )
    (folder / "crew.jsonc").write_text(
        f'{{\n  "name": "Product crew", // the crew\n  "agents": {json.dumps(sorted(agents))},\n'
        f'  "tasks": [\n{listed},\n  ],\n}}\n'
    )
    (folder / crew.MAPPING).write_text(mapping_text())
    return folder


def test_crewais_json_first_layout_draws_the_same_chart(
    v2_store_path: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rows = []
    for name, folder in (("yaml", crew_folder(tmp_path / "yaml")), ("json", json_first(tmp_path / "json"))):
        store = tmp_path / f"{name}.rl"
        shutil.copyfile(v2_store_path, store)
        home = Home(tmp_path / f"home-{name}")
        do_import(home, store, folder)
        rows.append(
            q(
                crew.chart_path(home),
                "MATCH (c:Crew)<-[:IN_CREW]-(r:Role)-[:MAY_USE_TOOL]->(t:Tool) "
                "OPTIONAL MATCH (r)-[:REPORTS_TO]->(b:Role) "
                "RETURN c.name AS crew, c.framework AS fw, r.name AS role, r.role AS title, r.goal AS goal, "
                "r.tasks AS tasks, b.name AS boss, collect(t.name) AS tools ORDER BY role",
            )
        )
    assert rows[0] == rows[1]
    assert [r["tasks"] for r in rows[1]] == [["review_decisions"], ["verify_fixes"], ["draft_help_answer"]]
    assert rows[1][0]["title"] == "Product lead for Billing, Search and Accounts"
    assert record(Home(tmp_path / "home-json"))["layout"] == "jsonc"
    run_printed_configs(Home(tmp_path / "home-json"), tmp_path / "json", monkeypatch)


@pytest.mark.parametrize(
    ("text", "plain"),
    [
        ('{"a": 1, // one\n "b": [1, 2,],}', '{"a": 1, \n "b": [1, 2]}'),
        (
            '{"url": "https://x.org/a,]", /* a\nb */ "c": "\\"//\\""}',
            '{"url": "https://x.org/a,]", \n "c": "\\"//\\""}',
        ),
        ("[1, 2 , \n ]", "[1, 2  \n ]"),
    ],
)
def test_jsonc_reads_as_crewai_writes_it(text: str, plain: str) -> None:
    assert crew.jsonc_to_json(text) == plain
    json.loads(plain)


JSON_REFUSALS: list[tuple[str, str, str]] = [
    ("both layouts", "both", r"holds both crew\.jsonc and config/agents\.yaml: keep the one CrewAI runs"),
    (
        "agent file missing",
        "no-file",
        r"crew\.jsonc lists the agent gemini, but there is no agents/gemini\.jsonc: add it",
    ),
    (
        "not JSONC",
        "broken",
        r"agents/claude-code\.jsonc is not valid JSONC \(.*\): fix it and import again\.",
    ),
    ("bad agent name", "name", r"The agent name '\.\./x' in crew\.jsonc must be letters, digits, _ and -\."),
    (
        "unknown task agent",
        "task",
        r"The task verify_fixes in crew\.jsonc names the agent nobody, which crew\.jsonc",
    ),
]


@pytest.mark.parametrize(("case", "how", "sentence"), JSON_REFUSALS, ids=[r[0] for r in JSON_REFUSALS])
def test_every_json_first_refusal_is_one_sentence(
    case: str, how: str, sentence: str, v2_store_path: Path, tmp_path: Path
) -> None:
    folder = json_first(tmp_path / "crew")
    crew_file = folder / "crew.jsonc"
    if how == "both":
        (folder / "config").mkdir()
        (folder / "config" / "agents.yaml").write_text(AGENTS)
    elif how == "no-file":
        (folder / "agents" / "gemini.jsonc").unlink()
    elif how == "broken":
        (folder / "agents" / "claude-code.jsonc").write_text('{"role": "QA" "goal": "x"}')
    elif how == "name":
        crew_file.write_text(crew_file.read_text().replace('"chatgpt"', '"../x"', 1))
    else:
        crew_file.write_text(crew_file.read_text().replace('"agent": "claude-code"', '"agent": "nobody"'))
    home = tmp_path / "home"
    res = runner.invoke(
        app, ["crew", "import", str(folder), "--store", str(v2_store_path), "--home", str(home)]
    )
    assert res.exit_code == 1
    message = res.output.strip()
    assert re.search(sentence, message), message
    assert message.count("\n") == 0
    assert message.endswith(".")
    assert not (home / "grants").exists()


# The ledger: the chart beside the chain, never mixed with it -------------------------------------------


def test_a_ledger_with_a_crew_passes_ledger_check_and_ratchet(crewed: Crewed) -> None:
    assert ledger.check(crewed.home).ok
    res = runner.invoke(
        app,
        ["ratchet", "--agent", "chatgpt", "--store", str(crewed.store), "--home", str(crewed.home.root)],
        input="n\n",
    )
    assert res.exit_code == 0, res.output
    assert "chatgpt" in res.output


def _tampered(crewed: Crewed, tmp_path: Path, cypher: str) -> Path:
    copy = tmp_path / "ledger.rl"
    shutil.copyfile(crewed.chart, copy)
    with ledger.Ledger.open(copy, read_only=False) as db:
        db.run(cypher)
    return copy


@pytest.mark.parametrize(
    ("cypher", "problem"),
    [
        (
            "MATCH (r:Role {name: 'claude-code'}), (e:Entry {line: 1}) CREATE (r)-[:MAY_READ_DATA]->(e)",
            "the ledger mixes the org chart into the chain",
        ),
        (
            "MATCH (w:Walk) WITH w LIMIT 1 MATCH (t:Tool {name: 'find'}) CREATE (w)-[:MAY_USE_TOOL]->(t)",
            "the ledger mixes the org chart into the chain",
        ),
        (
            "MATCH (r:Role {name: 'claude-code'}), (p:Project) WITH r, p LIMIT 1 CREATE (p)-[:NEXT]->(r)",
            "the ledger mixes the org chart into the chain",
        ),
        (
            "MATCH (s:Step) WITH s LIMIT 1 MATCH (t:Tool {name: 'walk'}) CREATE (s)-[:MAY_USE_TOOL]->(t)",
            "the ledger mixes the org chart into the chain",
        ),
        (
            "MATCH (r:Ref) WITH r LIMIT 1 MATCH (q:Role {name: 'claude-code'}) CREATE (q)-[:REPORTS_TO]->(r)",
            "the ledger mixes the org chart into the chain",
        ),
        (
            "MATCH (p:Project) WITH p LIMIT 1 MATCH (q:Role {name: 'claude-code'}) "
            "CREATE (q)-[:MAY_READ_DATA]->(p)",
            "the ledger mixes the org chart into the chain",
        ),
        (
            "MATCH (e:Entry {line: 1}) SET e.crew = 'x', e.name = 'x', e:Role",
            "the ledger mixes the org chart into the chain",
        ),
        (
            "MATCH (r:Ref) WITH r LIMIT 1 SET r.name = 'x', r:Tool",
            "the ledger mixes the org chart into the chain",
        ),
        ("CREATE (:Secret {x: 1})", "holds what the chain does not say: Secret"),
        ("MATCH (r:Role {name: 'claude-code'}) SET r:Secret", "holds what the chain does not say: Secret"),
    ],
)
def test_any_mix_of_chart_and_chain_fails_the_check(
    crewed: Crewed, tmp_path: Path, cypher: str, problem: str
) -> None:
    copy = _tampered(crewed, tmp_path, cypher)
    found = ledger.check(crewed.home, copy)
    assert not found.ok
    assert found.problem is not None
    assert problem in found.problem
    with (
        Store.open(crewed.store) as st,
        pytest.raises(crew.CrewError, match="disagrees with the audit chain"),
    ):
        crew.drift(crewed.home, st, crewed.store, crewed.recs(st), ledger_file=copy)


@pytest.mark.parametrize(
    "cypher",
    [
        "MATCH (e:Entry {line: 1}) SET e:Role",
        "MATCH (r:Ref) WITH r LIMIT 1 SET r:Tool",
        "CREATE (:Role {crew: 'product-crew'})",
        "MATCH (r:Role {name: 'claude-code'}) CREATE (:Role {crew: r.crew, name: r.name})",
    ],
)
def test_the_ledger_refuses_an_org_node_without_its_key(crewed: Crewed, tmp_path: Path, cypher: str) -> None:
    """Relate's node keys on the org chart refuse a half-made Role or Tool before any check runs."""
    from relate.exceptions import IntegrityError

    with pytest.raises(IntegrityError, match="ConstraintValidationFailed"):
        _tampered(crewed, tmp_path, cypher)


# The chart heals from the grants ---------------------------------------------------------------------


def test_an_edited_chart_is_written_again_from_the_grants(fresh: Crewed) -> None:
    path = crew.chart_path(fresh.home)
    with ledger.Ledger.open(path, read_only=False) as db:
        db.run("MATCH (:Role {name: 'gemini'})-[u:MAY_USE_TOOL]->(:Tool {name: 'answer'}) DELETE u")
        db.run("MATCH (r:Role {name: 'gemini'}), (t:Tool {name: 'walk'}) CREATE (r)-[:MAY_USE_TOOL]->(t)")
    with Store.open(fresh.store) as st:
        v = crew.can(fresh.home, st, fresh.recs(st), "gemini", "walk", "Project:HLP")
    assert v.gate == "DENY"
    assert not v.chart
    assert v.agrees  # the chart was rewritten before it was asked
    tools = q(path, "MATCH (:Role {name: 'gemini'})-[:MAY_USE_TOOL]->(t) RETURN t.name AS t ORDER BY t")
    assert tools == [{"t": "answer"}, {"t": "find"}]


def test_a_revoked_grant_shows_at_once(fresh: Crewed) -> None:
    revoke(fresh.home, grant_of(fresh.home, "claude-code").token_id)
    with Store.open(fresh.store) as st:
        v = crew.can(fresh.home, st, fresh.recs(st), "claude-code", "find", "Project:QRY")
        readers = crew.who_can_read(fresh.home, st, fresh.recs(st), "Project:QRY")
    assert (v.gate, v.reason, v.allowed, v.chart, v.agrees) == ("DENY", "REVOKED", False, False, True)
    claude_code = next(r for r in readers.readers if r.role == "claude-code")
    assert claude_code.status == "revoked"
    assert not claude_code.active
    res = runner.invoke(app, ["crew", "show", "--home", str(fresh.home.root)])
    assert re.search(r"claude-code\s+claude-code\s+chatgpt\s+revoked", res.output), res.output


def test_an_expired_grant_shows_at_once(fresh: Crewed, monkeypatch: pytest.MonkeyPatch) -> None:
    """gemini's grant lives 28 days. Twenty-nine days on (the clock moved for Ratchet and Edgewise alike), the
    gate refuses it as expired, the chart says so with no import, and the 30-day grants still work."""
    import time

    later = time.time() + 29 * 86400
    monkeypatch.setattr(time, "time", lambda: later)
    with Store.open(fresh.store) as st:
        expired = crew.can(fresh.home, st, fresh.recs(st), "gemini", "find", "Project:HLP")
        active = crew.can(fresh.home, st, fresh.recs(st), "claude-code", "find", "Project:QRY")
    assert (expired.gate, expired.reason, expired.allowed, expired.chart, expired.agrees) == (
        "DENY",
        "EXPIRED",
        False,
        False,
        True,
    )
    assert (active.gate, active.allowed, active.agrees) == ("ALLOW", True, True)
    status = q(fresh.chart, "MATCH (r:Role {name: 'gemini'}) RETURN r.status AS status")
    assert status == [{"status": "expired"}]
    res = runner.invoke(app, ["crew", "show", "--home", str(fresh.home.root)])
    assert re.search(r"gemini\s+gemini\s+chatgpt\s+expired", res.output), res.output


# can: the gate's answer -------------------------------------------------------------------------------


def test_can_asks_the_gate_without_writing_to_the_owners_log(crewed: Crewed) -> None:
    before = crewed.home.audit_path.read_bytes()
    with Store.open(crewed.store) as st:
        allowed = crew.can(crewed.home, st, crewed.recs(st), "claude-code", "walk", "Project:QRY")
        refused = crew.can(crewed.home, st, crewed.recs(st), "gemini", "walk", "Project:HLP")
        hidden = crew.can(crewed.home, st, crewed.recs(st), "chatgpt", "find", "Ticket:LDR-13")
    assert (allowed.gate, allowed.allowed, allowed.agrees) == ("ALLOW", True, True)
    assert (refused.gate, refused.reason, refused.allowed, refused.agrees) == (
        "DENY",
        "CAVEAT_NOT_SATISFIED",
        False,
        True,
    )
    assert (hidden.gate, hidden.exists, hidden.linked, hidden.allowed, hidden.agrees) == (
        "ALLOW",
        True,
        False,
        False,
        True,
    )
    assert crewed.home.audit_path.read_bytes() == before  # the chain is byte for byte as it was


def test_can_exit_codes(crewed: Crewed) -> None:
    base = ["--home", str(crewed.home.root)]
    ok = runner.invoke(app, ["crew", "can", "claude-code", "find", "Project:QRY", *base])
    no = runner.invoke(app, ["crew", "can", "gemini", "walk", "Project:HLP", *base])
    assert ok.exit_code == 0
    assert "claude-code may call find on Project:QRY." in ok.output
    assert no.exit_code == 1
    assert "gemini may not call walk on Project:HLP." in no.output
    assert "CAVEAT_NOT_SATISFIED" in no.output
    assert "The org chart agrees with the gate and the walker." in no.output


def test_a_fence_after_the_import_stops_the_role_until_its_region_is_refreshed(fresh: Crewed) -> None:
    """A fence added after the regions were written: the walker refuses to open claude-code's region at all
    (it serves claude-code nothing, not even what the fence leaves alone) until ``edgewise region refresh``
    takes the fenced node out of it. can and who-can-read say so, with the walker's own reason."""
    with Store.open(fresh.store) as st:
        claude_code = next(
            s for s in crew.states(fresh.home, st, record(fresh.home)) if s.key == "claude-code"
        )
        tickets = sorted(n for n in claude_code.served if n.startswith("Ticket:QRY"))
    node, other = tickets[0], tickets[-1]
    with Store.open(fresh.store, read_only=False) as st:
        st.add_fences([{"id": "f-test", "selector": "test", "origin": "test", "items": [node]}])
    with Store.open(fresh.store) as st:
        v = crew.can(fresh.home, st, fresh.recs(st), "claude-code", "walk", other)
        readers = crew.who_can_read(fresh.home, st, fresh.recs(st), other)
    assert (v.gate, v.allowed, v.chart, v.agrees) == ("ALLOW", False, False, True)
    assert v.unserved is not None
    assert "written before a fence" in v.unserved
    assert "claude-code" in readers.others
    assert dict(readers.unserved)["claude-code"] == v.unserved
    with pytest.raises(EdgewiseUnavailable, match="written before a fence"):
        Edgewise.open(fresh.store, grant=grant_of(fresh.home, "claude-code"), home=fresh.home)
    res = runner.invoke(
        app,
        [
            "crew",
            "can",
            "claude-code",
            "walk",
            other,
            "--home",
            str(fresh.home.root),
            "--store",
            str(fresh.store),
        ],
    )
    assert res.exit_code == 1, res.output
    assert "claude-code's region is not served now: The region" in res.output

    region.add(
        fresh.store, [SCOPES / "claude-code.toml"], refresh=True, home=fresh.home
    )  # edgewise region refresh
    with Store.open(fresh.store) as st:
        fenced = crew.can(fresh.home, st, fresh.recs(st), "claude-code", "walk", node)
        back = crew.can(fresh.home, st, fresh.recs(st), "claude-code", "walk", other)
        readers = crew.who_can_read(fresh.home, st, fresh.recs(st), node)
        seen = region.who_can_see(st, node, {}, home=fresh.home)
    assert (fenced.unserved, fenced.linked, fenced.allowed, fenced.agrees) == (None, False, False, True)
    assert (back.unserved, back.allowed, back.agrees) == (None, True, True)
    assert "claude-code" in readers.others
    assert not readers.unserved
    assert not seen
    with Edgewise.open(fresh.store, grant=grant_of(fresh.home, "claude-code"), home=fresh.home) as ew:
        assert node not in ew.members
        assert other in ew.members
    assert ledger.check(fresh.home).ok


def test_a_withdrawn_item_is_held_back_from_the_role_at_once(fresh: Crewed) -> None:
    """The sync withdraws a node claude-code's region links to (its signed list, as a deleted note is): with
    no refresh, the walker stops serving it, and can, who-can-read and the chart's member count say so."""
    from edgewise import sync

    with Store.open(fresh.store) as st:
        claude_code = next(
            s for s in crew.states(fresh.home, st, record(fresh.home)) if s.key == "claude-code"
        )
        node = sorted(n for n in claude_code.served if n.startswith("Ticket:QRY"))[0]
        before = len(claude_code.served)
        sync._write_withdrawn(fresh.home, st.meta.store_id, [node])
    with Store.open(fresh.store) as st:
        v = crew.can(fresh.home, st, fresh.recs(st), "claude-code", "walk", node)
        readers = crew.who_can_read(fresh.home, st, fresh.recs(st), node)
        seen = region.who_can_see(st, node, {}, home=fresh.home)
    assert (v.gate, v.linked, v.held, v.allowed, v.chart, v.agrees) == (
        "ALLOW",
        True,
        True,
        False,
        False,
        True,
    )
    held = next(r for r in readers.readers if r.role == "claude-code")
    assert (held.count, held.held) == (0, 1)
    assert "claude-code" in readers.others
    assert not seen  # who-can-see holds it back too
    with Edgewise.open(fresh.store, grant=grant_of(fresh.home, "claude-code"), home=fresh.home) as ew:
        assert node not in ew.members
        assert len(ew.members) == before - 1
    data = q(
        fresh.chart, "MATCH (:Role {name: 'claude-code'})-[:MAY_READ_DATA]->(d:Data) RETURN d.members AS n"
    )
    assert data == [{"n": before - 1}]
    res = runner.invoke(
        app,
        [
            "crew",
            "can",
            "claude-code",
            "walk",
            node,
            "--home",
            str(fresh.home.root),
            "--store",
            str(fresh.store),
        ],
    )
    assert res.exit_code == 1, res.output
    assert "held back by a fence or the sync" in res.output
    assert "The org chart agrees with the gate and the walker." in res.output


# who-can-read: who-can-see's answer, by role -------------------------------------------------------------


def test_who_can_read_a_node_is_who_can_see(crewed: Crewed) -> None:
    with Store.open(crewed.store) as st:
        recs = crewed.recs(st)
        states = [s for rec in recs for s in crew.states(crewed.home, st, rec)]
        scopes = {s.region.id: s.scope for s in states if s.region is not None and s.scope is not None}
        for node in ("Ticket:QRY-12", "Project:HLP", "Ticket:LDR-13", "Project:LDR", "Decision:D-07"):
            found = crew.who_can_read(crewed.home, st, recs, node)
            seen = {x.region.id: x for x in region.who_can_see(st, node, scopes, home=crewed.home)}
            got = {r.region: r for r in found.readers if r.count}
            assert set(got) == set(seen) & set(scopes), node
            for rid, r in got.items():
                assert r.depth == seen[rid].depth
                assert r.path == (seen[rid].path.text() if seen[rid].path is not None else None)
    res = runner.invoke(app, ["crew", "who-can-read", "Ticket:LDR-13", "--home", str(crewed.home.root)])
    assert res.exit_code == 0
    assert "Ticket:LDR-13: 0 of 3 roles can read it." in res.output


def test_who_can_read_a_label_or_project_counts_what_each_role_reads(crewed: Crewed) -> None:
    with Store.open(crewed.store) as st:
        recs = crewed.recs(st)
        states = {s.key: s for rec in recs for s in crew.states(crewed.home, st, rec)}
        tickets = crew.who_can_read(crewed.home, st, recs, "Ticket")
        qry = crew.who_can_read(crewed.home, st, recs, "QRY")
        total = st.run("MATCH (n:Ticket) RETURN count(n) AS n")[0]["n"]
    assert tickets.total == total
    for r in tickets.readers:
        assert r.ids == frozenset(n for n in states[r.role].served if n.startswith("Ticket:"))
    assert {r.role for r in tickets.readers if r.count} == {"chatgpt", "claude-code"}
    assert tickets.others == ("gemini",)
    assert qry.kind == "project"
    assert qry.target == "Project:QRY"
    assert [r.role for r in qry.readers if r.count] == ["claude-code"]


def test_who_can_read_refuses_what_it_cannot_name(crewed: Crewed) -> None:
    res = runner.invoke(app, ["crew", "who-can-read", "Nothing", "--home", str(crewed.home.root)])
    assert res.exit_code == 1
    assert "Nothing is not a node id, a label or a project key of this store" in res.output


# drift: granted against exercised, and the ratchet's own proposal ------------------------------------------


def test_drift_counts_what_the_ratchet_counts(crewed: Crewed) -> None:
    with Store.open(crewed.store) as st:
        found = crew.drift(crewed.home, st, crewed.store, crewed.recs(st))
        recs = crewed.recs(st)
        states = {s.key: s for rec in recs for s in crew.states(crewed.home, st, rec)}
        for d in found.roles:
            s = states[d.role]
            assert s.grant is not None
            assert s.scope is not None
            calls = ratchet.calls(crewed.chart, s.grant, ratchet.now() - ratchet.parse_since("30d"))
            members = region.members(st, s.scope.region_id)
            used = ratchet.used(calls, s.scope, members)
            mine = ratchet.propose(st, s.grant.scope(), calls)
            row = d.row
            assert (row["questions"], row["calls"], row["refused"]) == (
                used.questions,
                used.calls,
                used.refused,
            )
            assert row["nodes_seen"] == len(used.shown) + used.outside
            assert set(row["labels_seen"]) == set(used.labels)
            assert {t for t, _ in used.links} <= set(row["links_followed"])
            assert d.proposal is not None
            assert ratchet.render(d.proposal, s.agent, "30d") == ratchet.render(mine, s.agent, "30d")
    by = {d.role: d.row for d in found.roles}
    assert by["gemini"]["denied"] == 1
    assert by["gemini"]["tools_denied"] == ["walk"]
    assert by["claude-code"]["denied"] == 0
    assert by["claude-code"]["questions"] == 1
    assert by["gemini"]["tools_called"] == ["find", "answer"]
    assert by["gemini"]["tools_unused"] == []
    assert "path" in by["claude-code"]["tools_unused"]


def test_drift_from_a_ledger_alone(crewed: Crewed, tmp_path: Path) -> None:
    """A copy of the ledger, away from the home and the store (the shadow count on another machine)."""
    copy = tmp_path / "copied-ledger.rl"
    shutil.copyfile(crewed.chart, copy)
    alone = crew.drift_from_ledger(copy, None, "30d")
    with Store.open(crewed.store) as st:
        full = crew.drift(crewed.home, st, crewed.store, crewed.recs(st))
    assert [d.row for d in alone.roles] == [d.row for d in full.roles]
    assert all(d.proposal is None for d in alone.roles)
    res = runner.invoke(
        app, ["crew", "drift", "--ledger-only", "--ledger", str(copy), "--home", str(tmp_path / "none")]
    )
    assert res.exit_code == 0, res.output
    assert "gemini: 1 call to walk" in res.output
    assert "--ledger-only" in res.output
    assert not (tmp_path / "none").exists()  # nothing was made where there is no home


# Every printed statement runs as printed ----------------------------------------------------------------


def test_every_printed_statement_runs_as_printed(crewed: Crewed) -> None:
    with Store.open(crewed.store) as st:
        recs = crewed.recs(st)
        made: list[tuple[crew.Statement, list[dict[str, Any]] | None]] = []
        rows, s = crew.show(crewed.chart, ["product-crew"])
        made.append((s, rows))
        for target in ("Ticket:QRY-12", "Ticket", "QRY"):
            made += [(x, None) for x in crew.who_can_read(crewed.home, st, recs, target).statements]
        made += [
            (x, None)
            for x in crew.can(crewed.home, st, recs, "claude-code", "walk", "Ticket:QRY-12").statements
        ]
        drift = crew.drift(crewed.home, st, crewed.store, recs)
        made += [(x, None) for x in drift.statements]
        for statement, expected in made:
            assert "$" not in statement.text  # every value is written in
            if statement.graph == "ledger":
                got = ledger.query(crewed.chart, statement.text)
                via_cli = runner.invoke(
                    app, ["ledger", "query", statement.text, "--home", str(crewed.home.root)]
                )
                assert via_cli.exit_code == 0, via_cli.output
            else:
                got = st.run(statement.text)
            if expected is not None:
                assert got == expected


def test_the_cli_prints_the_cypher_it_ran(crewed: Crewed) -> None:
    base = ["--home", str(crewed.home.root)]
    for args in (["show"], ["who-can-read", "QRY"], ["can", "chatgpt", "find", "Project:TLY"], ["drift"]):
        res = runner.invoke(app, ["crew", *args, *base])
        assert res.exit_code == 0, res.output
        blocks = re.findall(r"Cypher \((ledger|store)\):\n((?:  .*\n?)+)", res.output)
        assert blocks, args
        with Store.open(crewed.store) as st:
            for graph, body in blocks:
                text = "\n".join(line[2:] for line in body.rstrip("\n").split("\n"))
                if graph == "ledger":
                    ledger.query(crewed.chart, text)
                else:
                    st.run(text)


# Config text ----------------------------------------------------------------------------------------------


def test_configs_start_edgewise_serve_with_the_roles_own_grant(crewed: Crewed) -> None:
    import ast

    rec = record(crewed.home)
    for key, crewai_text, langgraph_text in crew.configs(crewed.home, rec):
        grant_file = rec["roles"][key]["grant_file"]
        for text in (crewai_text, langgraph_text):
            compile(text, f"<{key}>", "exec", flags=ast.PyCF_ALLOW_TOP_LEVEL_AWAIT)
            assert f'"{grant_file}"' in text
            assert '"serve"' in text
            assert f'"{crewed.store}"' in text
        assert "MCPServerAdapter(" in crewai_text
        assert "StdioServerParameters(" in crewai_text
        assert '"transport": "stdio"' in langgraph_text
        assert "MultiServerMCPClient(" in langgraph_text
    res = runner.invoke(
        app,
        [
            "crew",
            "config",
            "product-crew",
            "--role",
            "gemini",
            "--for",
            "langgraph",
            "--home",
            str(crewed.home.root),
        ],
    )
    assert res.exit_code == 0
    assert "edgewise-gemini" in res.output
    assert "CrewAI" not in res.output


def test_the_printed_configs_run_as_pasted(crewed: Crewed, monkeypatch: pytest.MonkeyPatch) -> None:
    run_printed_configs(crewed.home, crewed.folder, monkeypatch)


def run_printed_configs(home: Home, folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Each printed block runs as pasted, in the crew's folder: CrewAI's and LangGraph's classes are
    stand-ins (neither is installed here; the docs cite their sources), the MCP SDK's
    StdioServerParameters and the crew's agents.yaml are real, and each framework is handed exactly the
    server the role's walks start."""
    import ast
    import sys
    import types

    from mcp import StdioServerParameters

    got: dict[str, Any] = {}

    class MCPServerAdapter:
        def __init__(self, params: Any) -> None:
            got["crewai"] = params

        def __enter__(self) -> list[str]:
            return ["find"]

        def __exit__(self, *exc: object) -> None:
            return None

    class Agent:
        def __init__(self, **fields: Any) -> None:
            got["agent"] = fields.get("config", fields)

    class MultiServerMCPClient:
        def __init__(self, connections: dict[str, Any]) -> None:
            got["langgraph"] = connections

        async def get_tools(self, *, server_name: str) -> list[str]:
            return [server_name]

    def module(name: str, **attrs: Any) -> types.ModuleType:
        m = types.ModuleType(name)
        for k, v in attrs.items():
            setattr(m, k, v)
        return m

    monkeypatch.setitem(sys.modules, "crewai", module("crewai", Agent=Agent))
    monkeypatch.setitem(
        sys.modules, "crewai_tools", module("crewai_tools", MCPServerAdapter=MCPServerAdapter)
    )
    monkeypatch.setitem(sys.modules, "langchain_mcp_adapters", module("langchain_mcp_adapters"))
    monkeypatch.setitem(
        sys.modules,
        "langchain_mcp_adapters.client",
        module("langchain_mcp_adapters.client", MultiServerMCPClient=MultiServerMCPClient),
    )
    monkeypatch.chdir(folder)
    rec = record(home)
    for key, crewai_text, langgraph_text in crew.configs(home, rec):
        args = crew.serve_args(rec["store_path"], rec["roles"][key]["grant_file"], home)
        exec(compile(crewai_text, f"<crewai {key}>", "exec"), {})
        params = got["crewai"]
        assert isinstance(params, StdioServerParameters)
        assert (params.command, params.args) == ("edgewise", args)
        assert " ".join(got["agent"]["role"].split()) == rec["roles"][key]["role"]
        assert " ".join(got["agent"]["backstory"].split()) == rec["roles"][key]["backstory"]
        names: dict[str, Any] = {}
        code = compile(langgraph_text, f"<langgraph {key}>", "exec", flags=ast.PyCF_ALLOW_TOP_LEVEL_AWAIT)
        pending = eval(code, names)  # top-level await: eval gives the coroutine to run
        if pending is not None:
            asyncio.run(pending)
        server = f"edgewise-{key}"
        assert got["langgraph"] == {server: {"command": "edgewise", "args": args, "transport": "stdio"}}
        var = re.sub(r"\W", "_", key)  # the printed code names claude-code's tools claude_code_tools
        assert names[f"{var}_tools"] == [server]


# MCP: nothing new is reachable, and hidden still looks like missing -----------------------------------------


def test_nothing_new_is_reachable_over_mcp(crewed: Crewed) -> None:
    from mcp import Client
    from mcp.types import Implementation

    from edgewise.mcp_server import Worker, build_server

    async def run() -> tuple[list[str], str, str, str]:
        grant = grant_of(crewed.home, "gemini")
        worker = Worker(lambda: Edgewise.open(crewed.store, grant=grant, home=crewed.home))

        async def resolve(ctx: Any) -> Worker:
            return worker

        server = build_server(resolve)
        try:
            async with Client(server, client_info=Implementation(name="crew-test", version="0")) as client:
                tools = sorted(t.name for t in (await client.list_tools()).tools)
                hit = await client.call_tool("find", {"text": "reset a password", "labels": ["Doc"]})
                walk = await client.call_tool("walk", {"node": "Project:HLP"})
                hidden = await client.call_tool("find", {"text": "Ticket:LDR-13"})
                return tools, _text(hit), _text(walk), _text(hidden)
        finally:
            worker.close()

    tools, hit, walk, hidden = asyncio.run(run())
    assert tools == sorted(TOOLS)  # the read tools, as before: no crew tool, no owner command
    assert "Doc:" in hit
    assert "CAVEAT_NOT_SATISFIED" in walk
    assert "LDR" not in hidden


def _text(result: Any) -> str:
    return "".join(getattr(c, "text", "") for c in result.content)


def test_hidden_and_missing_look_the_same_to_a_crew_role(crewed: Crewed) -> None:
    with Edgewise.open(crewed.store, grant=grant_of(crewed.home, "claude-code"), home=crewed.home) as ew:
        s = ew.start()
        refusals = []
        for node in ("Ticket:LDR-13", "Ticket:QRY-99999"):  # private and real; not in the store at all
            with pytest.raises(EdgewiseError) as e:
                ew.walk(node, session=s)
            refusals.append(str(e.value).replace(node, "<id>"))
    assert refusals[0] == refusals[1]


def test_the_chart_never_reaches_the_store(crewed: Crewed) -> None:
    with Store.open(crewed.store) as st:
        labels = {r["l"] for r in st.run("MATCH (n) UNWIND labels(n) AS l RETURN DISTINCT l")}
    assert not labels & crew.ORG_LABELS


def test_record_is_private(crewed: Crewed) -> None:
    path = crew.record_path(crewed.home, "product-crew")
    assert path.stat().st_mode & 0o777 == 0o600
    body = json.loads(path.read_text())
    assert body["format"] == crew.FORMAT
    assert body["store"] == grant_of(crewed.home, "chatgpt").store_id
