"""AutoGen teams in ``edgewise crew import``, on world v2.

What is proved here:

- the example crew, saved as an AutoGen team (real dumps from autogen-agentchat 0.7.5 are in
  tests/fixtures/autogen), draws the same org chart as the CrewAI example, role for role, with the llm
  each agent names added;
- a UserProxyAgent is a person and gets no role; the swarm imports; a team inside the team is refused;
- every refusal is one sentence naming the fix, and nothing is issued;
- no model_client field but the model's name, and no key, reaches the record, the chart or the output;
- auto-detection, the ``team =`` setting, and re-import are idempotent;
- the printed AutoGen block runs as pasted and hands AutoGen the server the role's walks start.
"""

from __future__ import annotations

import ast
import asyncio
import json
import re
import shutil
import sys
import types
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from edgewise import crew
from edgewise.cli import app
from edgewise.grants import Home
from tests.conftest import ROOT
from tests.test_crew import SCOPES, crew_folder, do_import, mapping_text, q

runner = CliRunner()
FIXTURES = ROOT / "tests" / "fixtures" / "autogen"
CHART = (
    "MATCH (c:Crew)<-[:IN_CREW]-(r:Role)-[:MAY_USE_TOOL]->(t:Tool) "
    "OPTIONAL MATCH (r)-[:REPORTS_TO]->(b:Role) "
    "RETURN c.name AS crew, r.name AS role, r.agent AS agent, r.role AS title, r.goal AS goal, "
    "b.name AS boss, collect(t.name) AS tools ORDER BY role"
)


def team_mapping(**changes: str) -> str:
    """The example's mapping for an AutoGen team: claude_code is the name AutoGen needs."""
    text = mapping_text(**changes).replace('framework = "crewai"', 'framework = "autogen"')
    return text.replace("[agents.claude-code]", "[agents.claude_code]")


def autogen_folder(
    where: Path, team: str = "roundrobin", *, mapping: str | None = None, file: str = "team.json"
) -> Path:
    folder = where / "crew"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / crew.MAPPING).write_text(mapping if mapping is not None else team_mapping())
    (folder / file).write_text((FIXTURES / f"team-{team}.json").read_text())
    return folder


def edited_team(folder: Path, edit: Any, file: str = "team.json") -> None:
    data = json.loads((folder / file).read_text())
    edit(data)
    (folder / file).write_text(json.dumps(data))


def on_store(v2_store_path: Path, tmp_path: Path) -> tuple[Path, Home]:
    store = tmp_path / "v2.rl"
    shutil.copyfile(v2_store_path, store)
    return store, Home(tmp_path / "home")


def record(home: Home) -> dict[str, Any]:
    rec = crew.load_record(home, "product-crew")
    assert rec is not None
    return rec


def run(args: list[str]) -> Any:
    return runner.invoke(app, args)


# The example crew -----------------------------------------------------------------------------------------


def test_the_example_crew_as_an_autogen_team_draws_the_same_chart(
    v2_store_path: Path, tmp_path: Path
) -> None:
    drawn = {}
    for name, folder in (
        ("crewai", crew_folder(tmp_path / "crewai")),
        ("autogen", autogen_folder(tmp_path / "autogen")),
    ):
        store, home = on_store(v2_store_path, tmp_path / name)
        do_import(home, store, folder)
        drawn[name] = (home, q(crew.chart_path(home), CHART))
    home, rows = drawn["autogen"]
    crewai_rows = drawn["crewai"][1]
    assert [r["role"] for r in rows] == ["chatgpt", "claude_code", "gemini"]
    assert [r["agent"] for r in rows] == ["chatgpt", "claude-code", "gemini"]
    for got, want in zip(rows, crewai_rows, strict=True):
        assert got["role"].replace("_", "-") == want["role"]
        assert got["crew"] == want["crew"]
        assert got["title"] == want["title"]
        assert got["boss"] == (want["boss"].replace("-", "_") if want["boss"] else None)
        assert got["tools"] == want["tools"]
    assert rows[0]["title"] == "Product lead for Billing, Search and Accounts"
    assert rows[0]["goal"].startswith("Know the decisions made in Billing")
    models = q(
        crew.chart_path(home),
        "MATCH (r:Role)-[:USES_MODEL]->(m:Model) RETURN r.name AS role, m.name AS model ORDER BY role",
    )
    assert models == [
        {"role": "chatgpt", "model": "gpt-4o"},
        {"role": "claude_code", "model": "gpt-4o-mini"},
        {"role": "gemini", "model": "gpt-4o-mini"},
    ]
    crews = q(crew.chart_path(home), "MATCH (c:Crew) RETURN c.framework AS fw")
    assert crews == [{"fw": "autogen"}]
    rec = record(home)
    assert (rec["framework"], rec["layout"]) == ("autogen", "RoundRobinGroupChat")
    assert all(r["tasks"] == [] for r in rec["roles"].values())


def test_the_import_says_what_it_read(v2_store_path: Path, tmp_path: Path) -> None:
    store, home = on_store(v2_store_path, tmp_path)
    folder = autogen_folder(tmp_path)
    res = run(["crew", "import", str(folder), "--store", str(store), "--home", str(home.root)])
    assert res.exit_code == 0, res.output
    first = res.output.splitlines()[0]
    assert first == f"product-crew: an autogen crew (RoundRobinGroupChat) of 3 agents, on {store}"
    assert "UserProxyAgent" not in res.output
    assert "AutoGen, claude_code (autogen_ext McpWorkbench over stdio):" in res.output
    assert "CrewAI," not in res.output
    assert "LangGraph," not in res.output


def test_a_user_proxy_is_a_person_with_no_role_and_no_grant(v2_store_path: Path, tmp_path: Path) -> None:
    store, home = on_store(v2_store_path, tmp_path)
    folder = autogen_folder(tmp_path, "selector-with-user")
    res = run(["crew", "import", str(folder), "--store", str(store), "--home", str(home.root)])
    assert res.exit_code == 0, res.output
    lines = res.output.splitlines()
    assert lines[0] == f"product-crew: an autogen crew (SelectorGroupChat) of 3 agents, on {store}"
    assert lines[1] == "user is a UserProxyAgent, a person: it gets no role and no grant."
    rec = record(home)
    assert sorted(rec["roles"]) == ["chatgpt", "claude_code", "gemini"]
    assert not list((home.root / "grants").glob("user*"))
    assert q(crew.chart_path(home), "MATCH (r:Role {name: 'user'}) RETURN r.name AS n") == []
    assert "gpt-4o" in {  # the selector's model client is not an agent's llm
        m["m"] for m in q(crew.chart_path(home), "MATCH (:Role)-[:USES_MODEL]->(m:Model) RETURN m.name AS m")
    }


def test_a_mapping_table_for_the_person_is_refused(v2_store_path: Path, tmp_path: Path) -> None:
    store, home = on_store(v2_store_path, tmp_path)
    folder = autogen_folder(
        tmp_path,
        "selector-with-user",
        mapping=team_mapping() + f'\n[agents.user]\nscope = "{SCOPES}/gemini.toml"\n',
    )
    res = run(["crew", "import", str(folder), "--store", str(store), "--home", str(home.root)])
    assert res.exit_code == 1
    assert res.output.strip() == (
        "[agents.user] in edgewise-crew.toml is for user, a UserProxyAgent: a person gets no role and no "
        "grant, so remove that table."
    )


def test_the_swarm_imports(v2_store_path: Path, tmp_path: Path) -> None:
    store, home = on_store(v2_store_path, tmp_path)
    mapping = (
        'crew = "product-crew"\nframework = "autogen"\n\n'
        f'[agents.planner]\nscope = "{SCOPES}/chatgpt.toml"\n\n'
        f'[agents.coder]\nscope = "{SCOPES}/claude-code.toml"\nreports_to = "planner"\n'
    )
    folder = autogen_folder(tmp_path, "swarm", mapping=mapping)
    res = run(["crew", "import", str(folder), "--store", str(store), "--home", str(home.root)])
    assert res.exit_code == 0, res.output
    assert res.output.splitlines()[0] == f"product-crew: an autogen crew (Swarm) of 2 agents, on {store}"
    rows = q(crew.chart_path(home), CHART)
    assert [(r["role"], r["boss"]) for r in rows] == [("coder", "planner"), ("planner", None)]
    # AutoGen fills in a description for an agent that has none of its own: it is the agent's own
    assert rows[0]["title"] == "An agent that provides assistance with ability to use tools."
    assert rows[0]["goal"].startswith("You are a helpful AI assistant")


def test_an_agent_with_an_mcp_workbench_imports(v2_store_path: Path, tmp_path: Path) -> None:
    team = json.loads((FIXTURES / "team-mcp-workbench.json").read_text())
    names = [p["config"]["name"] for p in team["config"]["participants"]]
    assert len(names) == len(set(names))
    mapping = 'crew = "product-crew"\nframework = "autogen"\n\n' + "".join(
        f'[agents.{n}]\nscope = "{SCOPES}/{s}.toml"\nagent = "{n.replace("_", "-")}"\n\n'
        for n, s in zip(names, ("chatgpt", "claude-code", "gemini"), strict=False)
    )
    folder = autogen_folder(tmp_path, "mcp-workbench", mapping=mapping)
    store, home = on_store(v2_store_path, tmp_path)
    do_import(home, store, folder)
    assert sorted(record(home)["roles"]) == sorted(names)


def test_a_nested_team_is_refused_naming_it_and_the_fix(v2_store_path: Path, tmp_path: Path) -> None:
    store, home = on_store(v2_store_path, tmp_path)
    folder = autogen_folder(tmp_path, "nested")
    res = run(["crew", "import", str(folder), "--store", str(store), "--home", str(home.root)])
    assert res.exit_code == 1
    assert res.output.strip() == (
        "The participant inner_team in team.json wraps a team (SocietyOfMindAgent): list the agents of "
        "that team as participants instead, and import again."
    )
    assert not (home.root / "grants").exists()


# Refusals -------------------------------------------------------------------------------------------------


def _drop(name: str) -> Any:
    return lambda d: d["config"].__setitem__(
        "participants", [p for p in d["config"]["participants"] if p["config"]["name"] != name]
    )


def _agent(d: dict[str, Any], i: int = 0) -> dict[str, Any]:
    cfg: dict[str, Any] = d["config"]["participants"][i]["config"]
    return cfg


def _part(d: dict[str, Any], i: int = 0) -> dict[str, Any]:
    part: dict[str, Any] = d["config"]["participants"][i]
    return part


REFUSALS: list[tuple[str, dict[str, Any], str]] = [
    (
        "not json",
        {"raw": "{nope"},
        r"team\.json is not valid JSON: save the team again with team\.dump_component",
    ),
    (
        "not a team",
        {"edit": lambda d: d.update(component_type="agent")},
        r"team\.json is not an AutoGen team",
    ),
    ("a list", {"raw": "[]"}, r"team\.json is not an AutoGen team"),
    (
        "no participants",
        {"edit": lambda d: d["config"].update(participants=[])},
        r"The team in team\.json has no participants",
    ),
    ("no provider", {"edit": lambda d: d.pop("provider")}, r"The team in team\.json has no provider like"),
    (
        "participant not an object",
        {"edit": lambda d: d["config"]["participants"].append("x")},
        r"Participant 4 of team\.json is not an agent component",
    ),
    (
        "no name",
        {"edit": lambda d: _agent(d).pop("name")},
        r"Participant 1 of team\.json needs a name of letters, digits and _",
    ),
    (
        "a name that is not an identifier",
        {"edit": lambda d: _agent(d).update(name="not valid")},
        r"Participant 1 of team\.json needs a name of letters, digits and _",
    ),
    (
        "a duplicate name",
        {"edit": lambda d: _agent(d, 1).update(name="chatgpt")},
        r"team\.json has two participants named chatgpt: AutoGen needs the names to differ",
    ),
    (
        "a participant that is a team",
        {"edit": lambda d: _part(d).update(component_type="team")},
        r"The participant chatgpt in team\.json is a team component \(AssistantAgent\), not an agent: list "
        r"its agents as participants",
    ),
    (
        "an agent that holds a team",
        {"edit": lambda d: _agent(d).update(team={"provider": "a.B"})},
        r"The participant chatgpt in team\.json wraps a team \(AssistantAgent\): list the agents of "
        r"that team",
    ),
    (
        "a description that is not text",
        {"edit": lambda d: _agent(d).update(description=["x"])},
        r"description of the participant chatgpt in team\.json must be text",
    ),
    (
        "a system message that is not text",
        {"edit": lambda d: _agent(d).update(system_message=3)},
        r"system_message of the participant chatgpt in team\.json must be text",
    ),
    (
        "a model client that is not a component",
        {"edit": lambda d: _agent(d).update(model_client="gpt-4o")},
        r"model_client of the participant chatgpt in team\.json must be a component whose config names "
        r"a model",
    ),
    (
        "a model that is not text",
        {"edit": lambda d: _agent(d)["model_client"]["config"].update(model=4)},
        r"model_client of the participant chatgpt in team\.json must be a component whose config names "
        r"a model",
    ),
    (
        "an agent with no table",
        {"mapping": team_mapping(gemini="")},
        r"The agent gemini in team\.json has no \[agents\.gemini\] table in edgewise-crew\.toml: add one "
        r"with its scope file",
    ),
    (
        "a table with no agent",
        {"mapping": team_mapping() + f'\n[agents.ivy]\nscope = "{SCOPES}/gemini.toml"\n'},
        r"\[agents\.ivy\] in edgewise-crew\.toml names no agent of team\.json: remove it or add ivy there",
    ),
    (
        "only people",
        {
            "edit": lambda d: d["config"].update(
                participants=[
                    {
                        "provider": "autogen_agentchat.agents.UserProxyAgent",
                        "component_type": "agent",
                        "config": {"name": "user"},
                    }
                ]
            )
        },
        r"The team in team\.json has no agents, only people: add an agent and import again",
    ),
    (
        "team beside another framework",
        {
            "mapping": 'team = "team.json"\n'
            + team_mapping().replace('framework = "autogen"', 'framework = "langgraph"')
        },
        r'team in edgewise-crew\.toml names an AutoGen team file: remove it, or set framework = "autogen"',
    ),
    (
        "team that is not a name",
        {"mapping": "team = 3\n" + team_mapping()},
        r'team in edgewise-crew\.toml must be a file name like "team\.json": fix it',
    ),
    (
        "a missing team file",
        {"mapping": 'team = "other.json"\n' + team_mapping()},
        r"There is no other\.json beside .*: save the team with team\.dump_component\(\) and put it there",
    ),
    (
        "no team file",
        {"unlink": True},
        r"There is no team\.json beside .*: save the team with team\.dump_component\(\) and put it there",
    ),
]


@pytest.mark.parametrize(("case", "change", "sentence"), REFUSALS, ids=[r[0] for r in REFUSALS])
def test_every_refusal_is_one_sentence_naming_the_fix(
    case: str, change: dict[str, Any], sentence: str, v2_store_path: Path, tmp_path: Path
) -> None:
    folder = autogen_folder(tmp_path, mapping=change.get("mapping"))
    if "edit" in change:
        edited_team(folder, change["edit"])
    if "raw" in change:
        (folder / "team.json").write_text(change["raw"])
    if change.get("unlink"):
        (folder / "team.json").unlink()
        (folder / crew.MAPPING).write_text(team_mapping())
    store, home = on_store(v2_store_path, tmp_path)
    res = run(["crew", "import", str(folder), "--store", str(store), "--home", str(home.root)])
    assert res.exit_code == 1, res.output
    message = res.output.strip()
    assert re.search(sentence, message), message
    assert message.count("\n") == 0
    assert message.endswith(".")
    assert "Traceback" not in res.output
    assert not (home.root / "grants").exists()


def test_a_mapping_for_the_person_and_nothing_else_never_reaches_a_traceback(
    v2_store_path: Path, tmp_path: Path
) -> None:
    """Deeply nested or odd JSON is a sentence, never a traceback."""
    folder = autogen_folder(tmp_path)
    (folder / "team.json").write_text("[" * 100000)
    store, home = on_store(v2_store_path, tmp_path)
    res = run(["crew", "import", str(folder), "--store", str(store), "--home", str(home.root)])
    assert res.exit_code == 1
    assert res.output.strip().startswith("team.json is not valid JSON")


# What is kept ---------------------------------------------------------------------------------------------


def test_no_key_or_other_model_client_field_is_kept(v2_store_path: Path, tmp_path: Path) -> None:
    folder = autogen_folder(tmp_path)
    marker = "sk-not-a-real-key-0123456789"

    def plant(d: dict[str, Any]) -> None:
        for p in d["config"]["participants"]:
            client = p["config"]["model_client"]["config"]
            client.update(
                api_key=marker, base_url="https://llm.internal.example/v1", organization="org-secret"
            )
            p["config"]["model_client"]["config"].update(default_headers={"Authorization": marker})

    edited_team(folder, plant)
    store, home = on_store(v2_store_path, tmp_path)
    res = run(["crew", "import", str(folder), "--store", str(store), "--home", str(home.root)])
    assert res.exit_code == 0, res.output
    shown = run(["crew", "show", "--store", str(store), "--home", str(home.root)])
    texts = [res.output, shown.output, crew.record_path(home, "product-crew").read_text()]
    for query in (
        "MATCH (c:Crew) RETURN c.name AS a, c.framework AS b, c.folder AS c, c.digest AS d, c.store AS e",
        "MATCH (r:Role) RETURN r.name AS a, r.agent AS b, r.role AS c, r.goal AS d, r.grant AS e",
        "MATCH (m:Model) RETURN m.name AS a",
    ):
        texts.append(json.dumps(q(crew.chart_path(home), query)))
    for text in texts:
        for leaked in (marker, "llm.internal.example", "org-secret", "**********", "api_key", "base_url"):
            assert leaked not in text


def test_the_fixtures_hold_no_key() -> None:
    for file in FIXTURES.glob("team-*.json"):
        text = file.read_text()
        assert not re.search(r"sk-[A-Za-z0-9]", text), file.name
        assert not re.search(r'"api_key": "(?!\*+")', text), file.name


# Detection, the team setting, re-import ------------------------------------------------------------------


def test_autogen_is_detected_from_team_json_and_set_by_framework_or_team(
    v2_store_path: Path, tmp_path: Path
) -> None:
    plain = team_mapping().replace('framework = "autogen"\n', "")
    assert "framework" not in plain
    spec = crew.read_crew(autogen_folder(tmp_path / "detected", mapping=plain))
    assert (spec.framework, spec.layout) == ("autogen", "RoundRobinGroupChat")
    by_team = crew.read_crew(
        autogen_folder(tmp_path / "setting", mapping='team = "squad.json"\n' + plain, file="squad.json")
    )
    assert by_team.framework == "autogen"
    explicit = crew.read_crew(
        autogen_folder(
            tmp_path / "explicit",
            mapping='team = "squad.json"\n' + team_mapping(),
            file="squad.json",
        )
    )
    assert [r.key for r in explicit.roles] == ["chatgpt", "claude_code", "gemini"]


def test_a_crewai_folder_with_a_stray_team_json_stays_crewai(tmp_path: Path) -> None:
    folder = crew_folder(tmp_path)
    (folder / "team.json").write_text((FIXTURES / "team-roundrobin.json").read_text())
    assert crew.read_crew(folder).framework == "crewai"


def test_the_team_files_bytes_are_in_the_digest(tmp_path: Path) -> None:
    folder = autogen_folder(tmp_path)
    before = crew.read_crew(folder).digest
    edited_team(folder, lambda d: _agent(d).update(description="Changed"))
    assert crew.read_crew(folder).digest != before


def test_reimport_is_idempotent_and_shows_a_changed_description(v2_store_path: Path, tmp_path: Path) -> None:
    store, home = on_store(v2_store_path, tmp_path)
    folder = autogen_folder(tmp_path)
    args = [
        "crew",
        "import",
        str(folder),
        "--store",
        str(store),
        "--home",
        str(home.root),
        "--config",
        "none",
    ]
    first = run(args)
    assert first.exit_code == 0, first.output
    assert "Issued 3 grants, revoked 0." in first.output
    again = run(args)
    assert again.exit_code == 0, again.output
    assert "Nothing to change: the grants match" in again.output
    issued = {k: v["issued"] for k, v in record(home)["roles"].items()}
    edited_team(folder, lambda d: _agent(d).update(description="Head of product"))
    refused = run(args)
    assert "Nothing was changed. Run again with --yes" in refused.output
    assert q(crew.chart_path(home), CHART)[0]["title"] != "Head of product"
    changed = run([*args, "--yes"])
    assert changed.exit_code == 0, changed.output
    assert {k: v["issued"] for k, v in record(home)["roles"].items()} == issued  # a description is no regrant
    rows = q(crew.chart_path(home), CHART)
    assert rows[0]["title"] == "Head of product"
    run(args)
    assert q(crew.chart_path(home), CHART) == rows


# The printed config ---------------------------------------------------------------------------------------


def imported(v2_store_path: Path, tmp_path: Path, team: str = "roundrobin") -> tuple[Home, Path, Path]:
    store, home = on_store(v2_store_path, tmp_path)
    folder = autogen_folder(tmp_path, team)
    do_import(home, store, folder)
    return home, store, folder


def test_the_printed_autogen_block_runs_as_pasted(
    v2_store_path: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AutoGen's classes are stand-ins (autogen is not installed here; tests/live_autogen_check.py runs the
    real ones), the MCP SDK's own StdioServerParameters check the args, and AutoGen is handed exactly the
    server the role's walks start."""
    home, store, _ = imported(v2_store_path, tmp_path)
    rec = record(home)
    got: dict[str, Any] = {}

    class StdioServerParams:
        def __init__(self, *, command: str, args: list[str], read_timeout_seconds: int) -> None:
            got["params"] = (command, args, read_timeout_seconds)

    class McpWorkbench:
        def __init__(self, server_params: Any) -> None:
            got["workbench_params"] = server_params

        async def __aenter__(self) -> str:
            return "workbench"

        async def __aexit__(self, *exc: object) -> None:
            return None

    class AssistantAgent:
        def __init__(self, name: str, **fields: Any) -> None:
            got["agent"] = (name, fields)

    class OpenAIChatCompletionClient:
        def __init__(self, *, model: str) -> None:
            self.model = model

    def module(name: str, **attrs: Any) -> types.ModuleType:
        m = types.ModuleType(name)
        for k, v in attrs.items():
            setattr(m, k, v)
        return m

    modules: dict[str, dict[str, Any]] = {
        "autogen_agentchat": {},
        "autogen_agentchat.agents": {"AssistantAgent": AssistantAgent},
        "autogen_ext": {},
        "autogen_ext.models": {},
        "autogen_ext.models.openai": {"OpenAIChatCompletionClient": OpenAIChatCompletionClient},
        "autogen_ext.tools": {},
        "autogen_ext.tools.mcp": {"McpWorkbench": McpWorkbench, "StdioServerParams": StdioServerParams},
    }
    for name, attrs in modules.items():
        monkeypatch.setitem(sys.modules, name, module(name, **attrs))
    seen = 0
    for key, text in crew.autogen_configs(home, rec):
        args = crew.serve_args(rec["store_path"], rec["roles"][key]["grant_file"], home)
        assert text.startswith(f"# {key}: {rec['roles'][key]['role']}\n")
        names: dict[str, Any] = {}
        code = compile(text, f"<autogen {key}>", "exec", flags=ast.PyCF_ALLOW_TOP_LEVEL_AWAIT)
        pending = eval(code, names)
        if pending is not None:
            asyncio.run(pending)
        assert got["params"] == ("edgewise", args, 60)
        assert got["workbench_params"] is names[f"{key}_edgewise"]
        name, fields = got["agent"]
        assert name == key
        assert fields["workbench"] == "workbench"
        assert fields["model_client"].model == rec["roles"][key]["llm"]
        assert fields["description"] == rec["roles"][key]["role"]
        assert fields["system_message"] == rec["roles"][key]["goal"]
        seen += 1
    assert seen == 3
    assert str(store) in json.dumps(got["params"])


def test_the_block_for_a_role_with_a_dash_names_its_agent_with_an_identifier(
    v2_store_path: Path, tmp_path: Path
) -> None:
    """``crew config --for autogen`` also works on a CrewAI crew, whose keys may hold a dash."""
    home, _, _ = imported(v2_store_path, tmp_path)
    rec = record(home)
    rec["roles"]["claude-code"] = rec["roles"].pop("claude_code")
    text = dict(crew.autogen_configs(home, rec))["claude-code"]
    compile(text, "<dash>", "exec", flags=ast.PyCF_ALLOW_TOP_LEVEL_AWAIT)
    assert "claude_code_workbench" in text


def test_crew_config_for_autogen_through_the_cli(v2_store_path: Path, tmp_path: Path) -> None:
    home, store, _ = imported(v2_store_path, tmp_path)
    base = ["crew", "config", "product-crew", "--home", str(home.root)]
    res = run([*base, "--role", "gemini", "--for", "autogen"])
    assert res.exit_code == 0, res.output
    assert "AutoGen, gemini (autogen_ext McpWorkbench over stdio):" in res.output
    assert "claude_code" not in res.output
    assert "McpWorkbench(server_params=gemini_edgewise)" in res.output
    assert f'"{record(home)["roles"]["gemini"]["grant_file"]}"' in res.output
    assert f'"{store}"' in res.output
    default = run(base)  # for an AutoGen crew, both means its own block
    assert default.exit_code == 0
    assert default.output.count("AutoGen, ") == 3
    assert "MultiServerMCPClient" not in default.output
    chosen = run([*base, "--for", "crewai"])
    assert "MCPServerAdapter" in chosen.output
    bad = run([*base, "--for", "dspy"])
    assert bad.exit_code == 1
    assert bad.output.strip() == "--for takes crewai, langgraph, autogen or both."
    assert run([*base, "--role", "ivy", "--for", "autogen"]).exit_code == 1


def test_crewai_and_langgraph_output_does_not_change(v2_store_path: Path, tmp_path: Path) -> None:
    store, home = on_store(v2_store_path, tmp_path)
    do_import(home, store, crew_folder(tmp_path))
    res = run(["crew", "config", "product-crew", "--home", str(home.root)])
    assert res.exit_code == 0
    assert "AutoGen" not in res.output
    assert res.output.count("CrewAI, ") == 3
    assert res.output.count("LangGraph, ") == 3
    first = run(
        ["crew", "import", str(crew_folder(tmp_path / "x")), "--store", str(store), "--home", str(home.root)]
    )
    assert first.output.splitlines()[0] == f"product-crew: a crewai crew of 3 agents, on {store}"
