"""The crew org chart: a team of agents as a graph of roles, tools and data, so "who may read what, with
which tools, under which limits" is a Cypher query over the grants that really bind them.

A crew is written for its framework (CrewAI's ``crew.jsonc`` with ``agents/<name>.jsonc``, as ``crewai
create crew`` lays it out now, or its classic ``config/agents.yaml``; AutoGen's saved team, ``team.json``,
read by ``crew_autogen.py``; or a plain list of named agents for LangGraph) plus one small Edgewise file
beside it, ``edgewise-crew.toml``, that names each agent's scope
file. ``edgewise crew import`` gives every role an agent identity and a grant on the store (``grants.py``:
a Ratchet token pinned to the scope, its region and an expiry), keeps what it did in the home
(``crews/<crew>.json``), and draws the org chart into the ledger, beside the receipts::

    (:Crew {name, framework, folder, digest, store})
    (:Role {crew, name, agent, role, goal, grant, tokens, status, tasks})-[:IN_CREW]->(:Crew)
    (:Role)-[:REPORTS_TO]->(:Role)   (:Role)-[:SUPERVISES]->(:Role)       when the mapping says reports_to
    (:Role)-[:MAY_USE_TOOL {grant, expires, expires_ms,
                            max_calls, per, per_ms, hours}]->(:Tool {name})   budget keys when it has one
    (:Role)-[:MAY_READ_DATA {grant, scope, scope_digest, expires, expires_ms, depth,
                             max_hops_per_session, max_items_per_session, max_chars_per_session,
                             max_items_per_call}]->(:Data {store, region, members, stored,
                             members_digest, rule_digest, labels, links, start, depth})
    (:Role)-[:USES_MODEL {pool, max_calls, max_chars, per, per_ms}]->(:Model {name})
                                   when the agent's config names an llm; the keys when its model has a budget

Every permission and limit on it is read from what is enforced, never from the crew's own config (only
the descriptions are: role, goal, tasks, reports_to and the llm a crew file names): a role's tools from its
signed token's tool caveat (``Grant.tools``), its expiry from the token, its limits from the scope text the
token pins by digest, its budget from the budget the token pins by digest (``Grant.budget``), its data from
the region stored in the store, less what a fence or the sync holds back (what the walker serves).
``tokens`` is the grant's token chain, the set of token ids its receipts carry, so a role joins its walks
with ``w.grant IN r.tokens``: granted against exercised is one statement.

A crew file may ask for budgets: ``[agents.<name>.budget]`` gives a tool calls per sliding window
(``find = { calls = 40, per = "1h" }``) and UTC hours, and ``[models."<llm>"]`` gives every role of the
crew on that llm one shared pool, ``<crew>/<llm>``, of characters and calls per window. The import pins
each role's budget in its token (``budgets.Budget``), and the walker checks it before every call
(``budgets.BudgetGuard``). ``budgets`` reads what each budget allows against what the receipts spent.

The org chart describes and indexes; the gate enforces. Before every query the chart of each crew is read
back and compared with what the grants and the store say now; if anything differs (an expiry passed, a
grant was revoked or narrowed, someone edited the ledger) it is written again from them. ``can`` asks the
gate itself (``grants.Gate.authorize``, with its log line written to a scratch file) and the walker's own
member set, and also evaluates the chart's Cypher: if the two ever disagree it says so, and the gate wins.

Nothing here is reachable over MCP: these are the owner's commands, on the owner's machine. Edgewise
enforces data reads and budgets through its own tools; it does not meter a crew's other tools, or what
its llm spends outside them.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import re
import tempfile
import tomllib
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

import relate
from pydantic import ValidationError

from . import durable, ledger, ratchet, region
from .budgets import SAID_CALLS, SAID_HOURS, SAID_MODEL, Budget, ModelBudget, ToolBudget, span_seconds
from .grants import (
    AGENT_NAME,
    BRIEF_TOOL,
    DENIED,
    KNOWN_TOOLS,
    TOOLS,
    Gate,
    Grant,
    GrantError,
    Home,
    attenuate_grant,
    grant_for_store,
    grant_status,
    load_agent,
    revoke,
    save_grant,
    scope_digest,
    supersede,
)
from .idlist import chunks
from .ledger import Ledger, LedgerError
from .region import Region, RegionError
from .schema import IDENT
from .scope import CompiledScope, Scope, ScopeError, compile_scope, link_pairs
from .store import Store

FORMAT = "edgewise-crew/1"
MAPPING = "edgewise-crew.toml"
AGENTS_YAML = Path("config") / "agents.yaml"
TASKS_YAML = Path("config") / "tasks.yaml"
CREW_JSON = (
    "crew.jsonc",
    "crew.json",
)  # CrewAI's JSON-first layout; agents/<name>.jsonc (or .json) beside it
TEAM_FILE = "team.json"  # an AutoGen team, saved with team.dump_component() (crew_autogen.py)
CREW_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,40}")
KEY = re.compile(r"[A-Za-z_][A-Za-z0-9_-]{0,62}")
# What a crew role can be granted: the read tools, and brief. Writing (remember) and proposing marks are
# not offered to a crew: they need the owner's settings, and a crew import is no place to switch them on.
CREW_TOOLS = (*TOOLS, BRIEF_TOOL)
DEFAULT_EXPIRES = "30d"
FRAMEWORKS = ("crewai", "langgraph", "autogen")

ORG_LABELS = ledger.ORG_LABELS
ORG_TYPES = ledger.ORG_TYPES
CONSTRAINTS = {
    "crew_name": "FOR (c:Crew) REQUIRE c.name IS NODE KEY",
    "role_key": "FOR (r:Role) REQUIRE (r.crew, r.name) IS NODE KEY",
    "tool_name": "FOR (t:Tool) REQUIRE t.name IS NODE KEY",
    "data_key": "FOR (d:Data) REQUIRE (d.store, d.region) IS NODE KEY",
    "model_name": "FOR (m:Model) REQUIRE m.name IS NODE KEY",
}


class CrewError(ValueError):
    """A crew cannot be imported or asked about. The message is one sentence that says why and what to do."""


# Cypher, printed as it ran ----------------------------------------------------------------------------


@dataclass(frozen=True)
class Statement:
    """One Cypher statement as it ran: on the ledger or on the store, with every value written in, so the
    text pastes into ``edgewise ledger query`` (or runs on the store) as it is."""

    graph: Literal["ledger", "store"]
    text: str


def literal(value: Any) -> str:
    """A value as a Cypher literal."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"
    if isinstance(value, list | tuple | frozenset | set):
        items = sorted(value) if isinstance(value, frozenset | set) else value
        return "[" + ", ".join(literal(v) for v in items) + "]"
    raise TypeError(f"no Cypher literal for {type(value).__name__}")


_PARAM = re.compile(r"\$([A-Za-z_][A-Za-z0-9_]*)")


def inline(template: str, params: Mapping[str, Any]) -> str:
    """``template`` with each ``$name`` replaced by its value as a literal."""
    return _PARAM.sub(lambda m: literal(params[m.group(1)]), template)


def _ident(label: str) -> str:
    if not IDENT.fullmatch(label):
        raise CrewError(f"{label!r} is not a label this store can hold.")
    return label


# Reading a crew folder ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class RoleSpec:
    """One agent of a crew folder, as its framework config and the mapping describe it."""

    key: str  # its key in config/agents.yaml (or its name in a LangGraph mapping)
    agent: str  # the Edgewise agent identity that holds its grant
    scope_file: Path
    scope_text: str
    scope: Scope
    reports_to: str | None
    expires: str
    tools: tuple[str, ...]
    role: str = ""
    goal: str = ""
    llm: str | None = None
    tasks: tuple[str, ...] = ()
    backstory: str = ""  # kept in the home's record for the printed CrewAI config; never in the chart
    budget: Budget | None = None  # what its grant will pin: [agents.<key>.budget] and its llm's [models]

    @property
    def ttl(self) -> float:
        return ratchet.parse_since(self.expires).total_seconds()


@dataclass(frozen=True)
class CrewSpec:
    name: str
    framework: str
    folder: Path
    digest: str
    roles: tuple[RoleSpec, ...]
    layout: str | None = None  # CrewAI's: "jsonc" (crew.jsonc, agents/) or "yaml" (config/agents.yaml);
    # AutoGen's: the team's kind (RoundRobinGroupChat, SelectorGroupChat, Swarm, ...)
    people: tuple[str, ...] = ()  # AutoGen's UserProxyAgents: persons in the team, with no role and no grant

    def role(self, key: str) -> RoleSpec:
        return next(r for r in self.roles if r.key == key)


def _text(value: Any) -> str:
    """A YAML text field on one line: CrewAI folds role and goal over lines with ``>``."""
    return " ".join(str(value).split()) if value is not None else ""


def _read_toml(path: Path) -> dict[str, Any]:
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as e:
        raise CrewError(f"{path.name} is not valid TOML ({e}): fix it and import again.") from e


def _read_yaml(path: Path, what: str) -> dict[str, Any]:
    """A classic CrewAI YAML file. PyYAML is imported here, not with the module: it is only needed for
    this layout, so every other command works without it."""
    try:
        import yaml  # type: ignore[import-untyped]
    except ImportError as e:  # pragma: no cover - PyYAML ships with the declared dependencies
        raise CrewError(f"Reading {what} needs PyYAML: install pyyaml, or use CrewAI's crew.jsonc.") from e
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as e:
        raise CrewError(f"{what} is not valid YAML ({e}): fix it and import again.") from e
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise CrewError(f"{what} must map each name to its settings: fix it and import again.")
    return data


def jsonc_to_json(text: str) -> str:
    """JSONC as CrewAI reads it (``//`` and ``/* */`` comments, trailing commas) as plain JSON. Strings are
    copied as they are, so a ``//`` inside one (a URL) stays; a block comment keeps its line breaks, so a
    parse error still names the right line."""
    out: list[str] = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c == '"':
            j = i + 1
            while j < n and text[j] != '"':
                j += 2 if text[j] == "\\" else 1
            out.append(text[i : j + 1])
            i = j + 1
        elif text.startswith("//", i):
            j = text.find("\n", i)
            i = n if j < 0 else j
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            if j < 0:
                raise ValueError("a /* comment is never closed")
            out.append("\n" * text.count("\n", i, j) or " ")
            i = j + 2
        else:
            out.append(c)
            i += 1
    plain = "".join(out)
    # A comma with only white space before the } or ] that closes its object or list (outside strings).
    kept: list[str] = []
    i, n = 0, len(plain)
    while i < n:
        c = plain[i]
        if c == '"':
            j = i + 1
            while j < n and plain[j] != '"':
                j += 2 if plain[j] == "\\" else 1
            kept.append(plain[i : j + 1])
            i = j + 1
            continue
        if c == ",":
            j = i + 1
            while j < n and plain[j] in " \t\r\n":
                j += 1
            if j < n and plain[j] in "}]":
                i += 1
                continue
        kept.append(c)
        i += 1
    return "".join(kept)


def _read_jsonc(path: Path, what: str) -> Any:
    try:
        return json.loads(jsonc_to_json(path.read_text(encoding="utf-8")))
    except (ValueError, UnicodeDecodeError) as e:
        raise CrewError(f"{what} is not valid JSONC ({_short(e)}): fix it and import again.") from e


def _crew_json(root: Path) -> Path | None:
    return next((root / f for f in CREW_JSON if (root / f).is_file()), None)


def _crewai_classic(root: Path) -> tuple[str, dict[str, dict[str, Any]], dict[str, list[str]], list[bytes]]:
    """CrewAI's classic layout: ``config/agents.yaml`` and, when present, ``config/tasks.yaml``."""
    agents_path = root / AGENTS_YAML
    where = str(AGENTS_YAML)
    texts = [agents_path.read_bytes()]
    agents = _read_yaml(agents_path, where)
    if not agents:
        raise CrewError(f"{where} names no agents.")
    described: dict[str, dict[str, Any]] = {}
    for key, body in agents.items():
        if not isinstance(body, dict):
            raise CrewError(f"The agent {key} in {where} must map role, goal and the rest.")
        described[str(key)] = body
    tasks: dict[str, list[str]] = {}
    tasks_path = root / TASKS_YAML
    if tasks_path.is_file():
        texts.append(tasks_path.read_bytes())
        for task, body in _read_yaml(tasks_path, str(TASKS_YAML)).items():
            who = body.get("agent") if isinstance(body, dict) else None
            if who is None:
                continue
            if str(who) not in described:
                raise CrewError(
                    f"The task {task} in {TASKS_YAML} names the agent {who}, which {where} does not have: "
                    "fix agent in that task."
                )
            tasks.setdefault(str(who), []).append(str(task))
    return where, described, tasks, texts


def _crewai_json(
    root: Path, crew_file: Path
) -> tuple[str, dict[str, dict[str, Any]], dict[str, list[str]], list[bytes]]:
    """CrewAI's JSON-first layout (``crewai create crew``): ``crew.jsonc`` lists the agents and the tasks,
    and each agent is ``agents/<name>.jsonc`` (or ``.json``; CrewAI prefers the ``.jsonc`` file)."""
    where = crew_file.name
    texts = [crew_file.read_bytes()]
    spec = _read_jsonc(crew_file, where)
    names = spec.get("agents") if isinstance(spec, dict) else None
    if not isinstance(names, list) or not names or not all(isinstance(a, str) for a in names):
        raise CrewError(
            f'{where} must list its agents, like "agents": ["researcher"]: fix it and import again.'
        )
    described: dict[str, dict[str, Any]] = {}
    for key in names:
        if not KEY.fullmatch(key):
            raise CrewError(f"The agent name {key!r} in {where} must be letters, digits, _ and -.")
        if key in described:
            raise CrewError(f"{where} lists the agent {key} twice: keep one.")
        file = next(
            (
                root / "agents" / f"{key}{x}"
                for x in (".jsonc", ".json")
                if (root / "agents" / f"{key}{x}").is_file()
            ),
            None,
        )
        if file is None:
            raise CrewError(
                f"{where} lists the agent {key}, but there is no agents/{key}.jsonc: add it or remove {key} "
                f"from {where}."
            )
        texts.append(file.read_bytes())
        body = _read_jsonc(file, f"agents/{file.name}")
        if not isinstance(body, dict):
            raise CrewError(f"agents/{file.name} must be an object with role, goal and the rest.")
        described[key] = body
    tasks: dict[str, list[str]] = {}
    listed = spec.get("tasks", [])
    if not isinstance(listed, list):
        raise CrewError(f"tasks in {where} must be a list of tasks: fix it and import again.")
    for n, task in enumerate(listed, 1):
        who = task.get("agent") if isinstance(task, dict) else None
        if who is None:
            continue
        name = str(task.get("name") or f"task {n}")
        if str(who) not in described:
            raise CrewError(
                f"The task {name} in {where} names the agent {who}, which {where} does not list: fix agent "
                "in that task."
            )
        tasks.setdefault(str(who), []).append(name)
    return where, described, tasks, texts


def _expires(text: Any, where: str) -> str:
    if not isinstance(text, str):
        raise CrewError(f"The lifetime in {where} must be a time span like 30d, 12h or 90m: fix expires.")
    try:
        ratchet.parse_since(text)
    except ratchet.NarrowingError as e:
        raise CrewError(f"The lifetime {text!r} in {where} is not a time span like 30d, 12h or 90m.") from e
    return text.strip()


def _tools(value: Any, key: str) -> tuple[str, ...]:
    if value is None:
        return TOOLS
    if not isinstance(value, list) or not value or not all(isinstance(t, str) for t in value):
        raise CrewError(f'tools in [agents.{key}] must be a list of tool names, like ["find", "answer"].')
    for t in value:
        if t not in CREW_TOOLS:
            raise CrewError(
                f"The agent {key} asks for the tool {t!r}, which a crew role cannot be granted: choose from "
                f"{', '.join(CREW_TOOLS)}."
            )
    return tuple(t for t in KNOWN_TOOLS if t in value)


AGENT_SETTINGS = {"scope", "agent", "reports_to", "expires", "tools", "budget"}
LANGGRAPH_SETTINGS = {"role", "goal", "llm", "name"}
TOP_SETTINGS = {"crew", "framework", "expires", "agents", "team", "models"}
MODEL_SETTINGS = ("calls", "chars", "per")


def _invalid(e: ValidationError) -> str:
    """The first thing pydantic found wrong with a budget, as a short phrase: ``calls: input should be
    greater than or equal to 1``."""
    err = e.errors()[0]
    where = ".".join(str(x) for x in err.get("loc", ()))
    if err.get("type") == "extra_forbidden":
        return f"{where} is not a budget setting"
    msg = str(err.get("msg", "")).removeprefix("Value error, ")
    msg = msg[:1].lower() + msg[1:]
    return f"{where}: {msg}" if where else msg


def _tool_budgets(value: Any, key: str, tools: Sequence[str]) -> dict[str, ToolBudget]:
    """``[agents.<key>.budget]``: one budget per tool the role is granted."""
    where = f"[agents.{key}.budget]"
    if not isinstance(value, dict) or not value:
        raise CrewError(
            f"{where} in {MAPPING} must give a granted tool its budget, like "
            'find = { calls = 40, per = "1h" }.'
        )
    out: dict[str, ToolBudget] = {}
    for tool, spec in value.items():
        if tool not in tools:
            raise CrewError(
                f"{where} in {MAPPING} budgets the tool {tool!r}, which the agent {key} is not granted: "
                f"budget one of {', '.join(tools)}."
            )
        if not isinstance(spec, dict):
            raise CrewError(
                f"The budget for {tool} in {where} must be a table, like "
                f'{tool} = {{ calls = 40, per = "1h" }}.'
            )
        try:
            out[tool] = ToolBudget.model_validate(spec)
        except ValidationError as e:
            raise CrewError(
                f"The budget for {tool} of the agent {key} is not valid ({_invalid(e)}): fix {tool} in "
                f"{where}."
            ) from e
    return out


def _model_budgets(value: Any, crew_name: str, roles: Sequence[RoleSpec]) -> dict[str, ModelBudget]:
    """``[models."<llm>"]``: the budget every role of the crew on that llm shares, as the pool
    ``<crew>/<llm>``."""
    if value is None:
        return {}
    if not isinstance(value, dict) or not all(isinstance(v, dict) for v in value.values()):
        raise CrewError(
            f'models in {MAPPING} must hold one [models."<llm>"] table per model, with chars, calls and per.'
        )
    used = sorted({r.llm for r in roles if r.llm is not None})
    out: dict[str, ModelBudget] = {}
    for llm, table in value.items():
        where = f'[models."{llm}"]'
        if llm not in used:
            names = f"they use {', '.join(used)}" if used else "none of them names an llm"
            raise CrewError(
                f"{where} in {MAPPING} is for a model no agent of this crew uses ({names}): fix the name or "
                "remove the table."
            )
        for k in table:
            if k not in MODEL_SETTINGS:
                raise CrewError(
                    f"{where} in {MAPPING} has an unknown setting {k!r}: the settings are calls, chars "
                    "and per."
                )
        try:
            out[llm] = ModelBudget.model_validate({**table, "name": llm, "pool": f"{crew_name}/{llm}"})
        except ValidationError as e:
            raise CrewError(
                f"The budget of the model {llm} is not valid ({_invalid(e)}): fix {where} in {MAPPING}."
            ) from e
    return out


def read_crew(folder: str | Path) -> CrewSpec:
    """The crew a folder describes: CrewAI's ``config/agents.yaml`` (and ``config/tasks.yaml`` when
    present) with the mapping beside it, or the mapping alone for a LangGraph crew. Every refusal is one
    sentence naming the agent and the fix. Scopes are read and parsed here; whether they fit the store is
    checked when the crew is imported on it (``check_scopes``)."""
    root = Path(folder)
    if not root.is_dir():
        raise CrewError(f"There is no crew folder at {root}.")
    mapping_path = root / MAPPING
    if not mapping_path.is_file():
        raise CrewError(
            f"{root} has no {MAPPING}: add one that names each agent's scope file (see "
            "examples/crew-org-chart)."
        )
    mapping = _read_toml(mapping_path)
    for k in mapping:
        if k not in TOP_SETTINGS:
            raise CrewError(
                f"{MAPPING} has an unknown setting {k!r}: the settings are crew, framework, expires, team, "
                'the [agents.<name>] tables and the [models."<llm>"] tables.'
            )
    agents_path = root / AGENTS_YAML
    crew_file = _crew_json(root)
    detected = (
        "crewai"
        if agents_path.is_file() or crew_file is not None
        else "autogen"
        if "team" in mapping or (root / TEAM_FILE).is_file()
        else "langgraph"
    )
    framework = str(mapping.get("framework", detected))
    if framework not in FRAMEWORKS:
        raise CrewError(f"framework in {MAPPING} must be crewai, langgraph or autogen, not {framework!r}.")
    if "team" in mapping and framework != "autogen":
        raise CrewError(
            f'team in {MAPPING} names an AutoGen team file: remove it, or set framework = "autogen".'
        )
    name = str(mapping.get("crew", root.resolve().name)).lower().replace("_", "-")
    if not CREW_NAME.fullmatch(name):
        raise CrewError(
            f"The crew name {name!r} must be lower-case letters, digits and hyphens: set crew = in {MAPPING}."
        )
    default_expires = _expires(mapping.get("expires", DEFAULT_EXPIRES), MAPPING)

    tables = mapping.get("agents", {})
    if isinstance(tables, list):  # [[agents]] name = ..., scope = ...: the plain list form
        listed: dict[str, Any] = {}
        for t in tables:
            if not isinstance(t, dict) or not isinstance(t.get("name"), str):
                raise CrewError(f"Each [[agents]] entry in {MAPPING} needs a name and a scope.")
            if t["name"] in listed:
                raise CrewError(f"{MAPPING} lists the agent {t['name']} twice: keep one entry.")
            listed[t["name"]] = {k: v for k, v in t.items() if k != "name"}
        tables = listed
    if not isinstance(tables, dict):
        raise CrewError(f"{MAPPING} must hold one [agents.<name>] table per agent.")

    texts = [mapping_path.read_bytes()]
    described: dict[str, dict[str, Any]] = {}
    tasks: dict[str, list[str]] = {}
    layout: str | None = None
    people: tuple[str, ...] = ()
    if framework == "crewai":
        if crew_file is not None and agents_path.is_file():
            raise CrewError(
                f"{root} holds both {crew_file.name} and {AGENTS_YAML}: keep the one CrewAI runs and move "
                "the other away."
            )
        if crew_file is None and not agents_path.is_file():
            raise CrewError(
                f"{root} has no crew.jsonc or {AGENTS_YAML}: a CrewAI crew keeps its agents in one of them."
            )
        layout = "jsonc" if crew_file is not None else "yaml"
        where, described, tasks, read = (
            _crewai_json(root, crew_file) if crew_file is not None else _crewai_classic(root)
        )
        texts += read
        for key in described:
            if key not in tables:
                raise CrewError(
                    f"The agent {key} in {where} has no [agents.{key}] table in {MAPPING}: add one with its "
                    "scope file."
                )
        for key in tables:
            if key not in described:
                raise CrewError(
                    f"[agents.{key}] in {MAPPING} names no agent of {where}: remove it or add {key} there."
                )
    elif framework == "autogen":
        from .crew_autogen import read_team

        team = read_team(root, mapping.get("team"))
        where, described, tasks = team.where, team.described, team.tasks
        texts += team.texts
        layout, people = team.kind, team.people
        for key in tables:
            if key in people:
                raise CrewError(
                    f"[agents.{key}] in {MAPPING} is for {key}, a UserProxyAgent: a person gets no role and "
                    "no grant, so remove that table."
                )
        for key in described:
            if key not in tables:
                raise CrewError(
                    f"The agent {key} in {where} has no [agents.{key}] table in {MAPPING}: add one with its "
                    "scope file."
                )
        for key in tables:
            if key not in described:
                raise CrewError(
                    f"[agents.{key}] in {MAPPING} names no agent of {where}: remove it or add {key} there."
                )
    elif not tables:
        raise CrewError(f"{MAPPING} names no agents: add one [agents.<name>] table per agent.")

    roles: list[RoleSpec] = []
    for key, body in tables.items():
        if not KEY.fullmatch(key):
            raise CrewError(f"The agent name {key!r} must be letters, digits, _ and -.")
        if not isinstance(body, dict):
            raise CrewError(f"[agents.{key}] in {MAPPING} must be a table with a scope.")
        allowed = AGENT_SETTINGS | (LANGGRAPH_SETTINGS if framework == "langgraph" else set())
        for k in body:
            if k not in allowed:
                raise CrewError(
                    f"[agents.{key}] in {MAPPING} has an unknown setting {k!r}: the settings are "
                    f"{', '.join(sorted(allowed - {'name'}))}."
                )
        if not isinstance(body.get("scope"), str):
            raise CrewError(
                f'[agents.{key}] in {MAPPING} has no scope: add scope = "<path to a scope file>".'
            )
        scope_file = (root / body["scope"]).resolve()
        if not scope_file.is_file():
            raise CrewError(
                f"The scope file {body['scope']} for the agent {key} does not exist: fix scope in "
                f"[agents.{key}]."
            )
        scope_text = scope_file.read_text(encoding="utf-8")
        try:
            scope = Scope.from_toml(scope_text)
        except (ScopeError, ValueError) as e:
            raise CrewError(
                f"The scope file {body['scope']} for the agent {key} is not a valid scope ({_short(e)}): fix "
                "the file."
            ) from e
        agent = str(body.get("agent", key.lower().replace("_", "-")))
        if not AGENT_NAME.fullmatch(agent):
            raise CrewError(
                f"{agent!r} is not a valid Edgewise agent name for {key} (lower-case letters, digits and "
                f"hyphens): set agent = in [agents.{key}]."
            )
        boss = body.get("reports_to")
        if boss is not None and (not isinstance(boss, str) or boss not in tables):
            raise CrewError(
                f"The agent {key} reports to {boss}, which is not an agent of this crew: fix reports_to in "
                f"[agents.{key}]."
            )
        if boss == key:
            raise CrewError(f"The agent {key} cannot report to itself: fix reports_to in [agents.{key}].")
        info = described.get(key, body)
        llm = info.get("llm")
        tools = _tools(body.get("tools"), key)
        tool_budgets = _tool_budgets(body["budget"], key, tools) if "budget" in body else {}
        roles.append(
            RoleSpec(
                key=key,
                agent=agent,
                scope_file=scope_file,
                scope_text=scope_text,
                scope=scope,
                reports_to=boss,
                expires=_expires(body.get("expires", default_expires), f"[agents.{key}]"),
                tools=tools,
                role=_text(info.get("role")),
                goal=_text(info.get("goal")),
                llm=_text(llm) if isinstance(llm, str) and llm.strip() else None,
                tasks=tuple(tasks.get(key, ())),
                backstory=_text(info.get("backstory")),
                budget=Budget(tools=tool_budgets) if tool_budgets else None,
            )
        )
    models = _model_budgets(mapping.get("models"), name, roles)
    for i, r in enumerate(roles):
        model = models.get(r.llm) if r.llm is not None else None
        if model is not None:
            tools_budget = r.budget.tools if r.budget is not None else {}
            roles[i] = replace(r, budget=Budget(tools=tools_budget, model=model))
    _check_reporting(roles)
    seen: dict[tuple[str, str], str] = {}
    for r in roles:
        other = seen.setdefault((r.agent, r.scope.id), r.key)
        if other != r.key:
            raise CrewError(
                f"The agents {other} and {r.key} would share one grant ({r.agent} on scope {r.scope.id}): "
                "give "
                f"one of them its own agent = name."
            )
    digest = hashlib.sha256(b"\0".join(texts)).hexdigest()
    return CrewSpec(
        name, framework, root.resolve(), digest, tuple(sorted(roles, key=lambda r: r.key)), layout, people
    )


def _short(e: Exception) -> str:
    return " ".join(str(e).split())[:200]


def _check_reporting(roles: Sequence[RoleSpec]) -> None:
    boss = {r.key: r.reports_to for r in roles}
    for start in sorted(boss):
        chain = [start]
        here = boss[start]
        while here is not None:
            if here in chain:
                loop = [*chain[chain.index(here) :], here]
                raise CrewError(
                    f"The agents {' -> '.join(loop)} report to each other in a circle: break it in {MAPPING}."
                )
            chain.append(here)
            here = boss[here]


def check_scopes(spec: CrewSpec, store: Store) -> dict[str, CompiledScope]:
    """Each role's scope compiled against the store's schema, or the one-sentence refusal."""
    out: dict[str, CompiledScope] = {}
    for r in spec.roles:
        try:
            out[r.key] = compile_scope(r.scope, store.schema)
        except ScopeError as e:
            raise CrewError(
                f"The scope {r.scope.id} of the agent {r.key} does not fit this store ({_short(e)}): fix "
                f"{r.scope_file.name} or import the crew on the store it was written for."
            ) from e
    return out


# What a home holds of a crew ------------------------------------------------------------------------------


def records_dir(home: Home) -> Path:
    return home.root / "crews"


def record_path(home: Home, name: str) -> Path:
    if not CREW_NAME.fullmatch(name):
        raise CrewError(f"{name!r} is not a crew name.")
    return records_dir(home) / f"{name}.json"


def load_record(home: Home, name: str) -> dict[str, Any] | None:
    path = record_path(home, name)
    if not path.is_file():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("format") != FORMAT:
        raise CrewError(f"{path} is not an Edgewise crew record of format {FORMAT}.")
    return dict(data)


def records(home: Home) -> list[dict[str, Any]]:
    folder = records_dir(home)
    if not folder.is_dir():
        return []
    out = []
    for p in sorted(folder.glob("*.json")):
        rec = load_record(home, p.stem)
        if rec is not None:
            out.append(rec)
    return out


def _save_record(home: Home, rec: Mapping[str, Any]) -> None:
    data = json.dumps(rec, indent=2, sort_keys=True).encode("utf-8") + b"\n"
    durable.replace(record_path(home, str(rec["name"])), data, mode=0o600)


def _live(home: Home, role: Mapping[str, Any]) -> tuple[Grant | None, str]:
    """The grant a role's record points at, and its status: active, expired, revoked, invalid or missing."""
    try:
        grant = Grant.load(role["grant_file"])
    except (GrantError, OSError, ValueError):
        return None, "missing"
    status = grant_status(home, grant)
    return grant, status


# Planning an import ----------------------------------------------------------------------------------------

Action = Literal["add", "change", "remove", "keep"]


@dataclass(frozen=True)
class Step:
    key: str
    action: Action
    why: tuple[str, ...] = ()
    regrant: bool = False  # a new grant is issued for the role
    revokes: str | None = None  # the token id of a live grant this step revokes
    takes_over: bool = False  # it replaces a live grant this crew did not issue


@dataclass(frozen=True)
class Plan:
    crew: CrewSpec
    store_id: str
    steps: tuple[Step, ...]
    first: bool  # no record of this crew yet

    @property
    def changes(self) -> tuple[Step, ...]:
        return tuple(s for s in self.steps if s.action != "keep")

    @property
    def needs_yes(self) -> bool:
        """A re-import changes nothing without --yes; a first import needs it only to replace a live grant
        it did not issue."""
        if self.first:
            return any(s.takes_over for s in self.steps)
        return bool(self.changes)


def plan(home: Home, spec: CrewSpec, store: Store) -> Plan:
    """What an import of ``spec`` would do, role by role, against what the home holds now."""
    check_scopes(spec, store)
    store_id = store.meta.store_id
    rec = load_record(home, spec.name)
    if rec is not None and rec["store"] != store_id:
        raise CrewError(
            f"The crew {spec.name} was imported on store {rec['store']}, not {store_id}: import it on that "
            "store, or give this one another crew = name."
        )
    owners = _grant_owners(home, exclude=spec.name)
    old_roles: Mapping[str, Mapping[str, Any]] = rec["roles"] if rec else {}
    steps: list[Step] = []
    for r in spec.roles:
        path = home.grant_path(r.agent, r.scope.id, store_id)
        owner = owners.get(str(path))
        if owner is not None:
            raise CrewError(
                f"The grant of {r.agent} on scope {r.scope.id} belongs to the crew {owner}: give the agent "
                f"{r.key} its own agent = name in [agents.{r.key}]."
            )
        old = old_roles.get(r.key)
        if old is None:
            steps.append(_adding(home, r, path))
            continue
        steps.append(_changing(home, r, old, path))
    for key in sorted(set(old_roles) - {r.key for r in spec.roles}):
        grant, status = _live(home, old_roles[key])
        steps.append(
            Step(
                key,
                "remove",
                ("no longer in the crew",),
                revokes=grant.token_id if grant is not None and status == "active" else None,
            )
        )
    return Plan(spec, store_id, tuple(sorted(steps, key=lambda s: s.key)), first=rec is None)


def _grant_owners(home: Home, exclude: str) -> dict[str, str]:
    """Grant file path to the crew that holds it, for every other crew in the home."""
    out: dict[str, str] = {}
    for rec in records(home):
        if rec["name"] == exclude:
            continue
        for role in rec["roles"].values():
            out[str(role["grant_file"])] = str(rec["name"])
    return out


def _adding(home: Home, r: RoleSpec, path: Path) -> Step:
    try:
        held: Grant | None = Grant.load(path)
    except (GrantError, OSError, ValueError):
        held = None
    if held is not None and grant_status(home, held) == "active":
        return Step(
            r.key,
            "add",
            (f"replaces the live grant {held.token_id[:12]} of {r.agent} on scope {r.scope.id}",),
            regrant=True,
            revokes=held.token_id,
            takes_over=True,
        )
    return Step(r.key, "add", (), regrant=True)


def _changing(home: Home, r: RoleSpec, old: Mapping[str, Any], path: Path) -> Step:
    grant, status = _live(home, old)
    why: list[str] = []
    if status != "active":
        why.append(f"its grant is {status}")
    if r.agent != old["agent"]:
        why.append(f"its agent changed from {old['agent']} to {r.agent}")
    if grant is not None and status == "active":
        # The issued scope, not the one in force: a grant `edgewise ratchet` narrowed still answers to the
        # scope file it was issued from, so a re-import never undoes a narrowing.
        issued = grant.bindings[0]
        if issued.scope_digest != scope_digest(r.scope):
            why.append("its scope file changed")
    if tuple(old["tools"]) != r.tools:
        why.append(f"its tools changed to {', '.join(r.tools)}")
    if old["expires"] != r.expires:
        why.append(f"its lifetime changed to {r.expires}")
    if grant is not None and status == "active" and _digest(grant.budget) != _digest(r.budget):
        # The budget the live token pins, not the record's: the grant is what the walker enforces.
        if r.budget is None:
            why.append("its budget was removed")
        else:
            verb = "changed to" if grant.budget is not None else "is now"
            why.append(f"its budget {verb} {budget_words(r.budget, sep=', ')}")
    regrant = bool(why)
    if regrant and grant is not None and status == "active" and len(grant.bindings) > 1:
        why.append("the new grant starts from the scope file, not the ratchet's narrower scope")
    for label, now in (
        ("reports_to", r.reports_to),
        ("role", r.role),
        ("goal", r.goal),
        ("backstory", r.backstory),
        ("llm", r.llm),
        ("tasks", list(r.tasks)),
    ):
        if old.get(label) != now:
            why.append(f"its {label} changed")
    if not why:
        return Step(r.key, "keep")
    live = grant.token_id if grant is not None and status == "active" else None
    return Step(r.key, "change", tuple(why), regrant=regrant, revokes=live if regrant else None)


def _digest(budget: Budget | None) -> str | None:
    return budget.digest if budget is not None else None


def _calls(n: int) -> str:
    return f"{n:,} call{'' if n == 1 else 's'}"


def budget_words(budget: Budget, sep: str = "; ") -> str:
    """A budget in a line: ``find 40 calls per 1h; answer 10 calls per 1d, 08:00-20:00 UTC; model gpt-4o
    (pool product-crew/gpt-4o): 200,000 characters and 500 calls per 1d``."""
    parts: list[str] = []
    for tool in sorted(budget.tools, key=_tool_order):
        t = budget.tools[tool]
        said = [f"{_calls(t.calls)} per {t.per}"] if t.calls is not None else []
        said += [f"{t.hours} UTC"] if t.hours is not None else []
        parts.append(f"{tool} {', '.join(said)}")
    m = budget.model
    if m is not None:
        amounts = [f"{m.chars:,} characters"] if m.chars is not None else []
        amounts += [_calls(m.calls)] if m.calls is not None else []
        parts.append(f"model {m.name} (pool {m.pool}): {' and '.join(amounts)} per {m.per}")
    return sep.join(parts)


def tool_budget_props(t: ToolBudget) -> dict[str, Any]:
    """A tool budget as properties of ``MAY_USE_TOOL``: only the keys it has."""
    out: dict[str, Any] = {}
    if t.calls is not None and t.per is not None:
        out |= {"max_calls": t.calls, "per": t.per, "per_ms": span_seconds(t.per) * 1000}
    if t.hours is not None:
        out["hours"] = t.hours
    return out


def model_budget_props(m: ModelBudget) -> dict[str, Any]:
    """A model budget as properties of ``USES_MODEL``: its pool and limits, only the keys it has."""
    out: dict[str, Any] = {"pool": m.pool, "per": m.per, "per_ms": span_seconds(m.per) * 1000}
    if m.calls is not None:
        out["max_calls"] = m.calls
    if m.chars is not None:
        out["max_chars"] = m.chars
    return out


# Applying it ------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Applied:
    plan: Plan
    record: Mapping[str, Any]
    issued: Mapping[str, str]  # role key to the new token id
    revoked: tuple[str, ...]


def apply(home: Home, store_path: Path, p: Plan) -> Applied:
    """Carry out a plan: issue each new grant (the token pins the scope, region, tools and expiry), revoke
    each grant it replaces or removes, and keep the record. The record is written after every role, so an
    interrupted import is picked up by the next one."""
    spec = p.crew
    with durable.locked(record_path(home, spec.name)):
        rec = load_record(home, spec.name) or {
            "format": FORMAT,
            "name": spec.name,
            "store": p.store_id,
            "roles": {},
        }
        rec |= {
            "framework": spec.framework,
            "layout": spec.layout,
            "folder": str(spec.folder),
            "digest": spec.digest,
            "store_path": str(Path(store_path).resolve()),
            "imported": datetime.now(UTC).replace(microsecond=0).isoformat(),
        }
        issued: dict[str, str] = {}
        revoked: list[str] = []
        for step in p.steps:
            if step.action == "remove":
                if step.revokes is not None:
                    revoke(home, step.revokes)
                    revoked.append(step.revokes)
                rec["roles"].pop(step.key, None)
                _save_record(home, rec)
                continue
            r = spec.role(step.key)
            entry = dict(rec["roles"].get(step.key, {}))
            if step.regrant:
                grant = _issue(home, store_path, r)
                issued[r.key] = grant.token_id
                entry |= {
                    "grant_file": str(home.grant_path(r.agent, r.scope.id, p.store_id)),
                    "issued": grant.token_id,
                }
                if step.revokes is not None and step.revokes != grant.token_id:
                    if grant_status_of(home, step.revokes) == "active":
                        revoke(home, step.revokes)
                    revoked.append(step.revokes)
            entry |= {
                "agent": r.agent,
                "scope": r.scope.id,
                "scope_file": str(r.scope_file),
                "scope_digest": scope_digest(r.scope),
                "reports_to": r.reports_to,
                "expires": r.expires,
                "tools": list(r.tools),
                "role": r.role,
                "goal": r.goal,
                "backstory": r.backstory,
                "llm": r.llm,
                "tasks": list(r.tasks),
            }
            rec["roles"][r.key] = entry
            _save_record(home, rec)
        return Applied(p, rec, issued, tuple(revoked))


def grant_status_of(home: Home, token_id: str) -> str:
    """``active`` unless the revocation list already names the token (a replaced grant file's token is
    revoked by ``save_grant`` itself)."""
    from .grants import FileRevocationStore

    return "revoked" if FileRevocationStore(home.revoked_path).is_any_token_revoked([token_id]) else "active"


def _issue(home: Home, store_path: Path, r: RoleSpec) -> Grant:
    """A grant for one role, the way ``edgewise grant issue`` makes one (``grant_for_store``: the scope
    checked against the store, its region written, the agent created if new). Fewer tools than a read
    grant's five become a Ratchet attenuation, so the narrower set is in the signed token, and the wider
    token it came from is superseded before anything is saved."""
    grant = grant_for_store(
        home,
        store_path,
        agent=r.agent,
        scope_path=r.scope_file,
        ttl_seconds=r.ttl,
        save=False,
        brief=BRIEF_TOOL in r.tools,
        budget=r.budget,
    )
    if Scope.from_toml(grant.scope_toml) != r.scope:
        raise CrewError(f"The scope file of {r.key} changed while it was being imported: import again.")
    if set(grant.tools) != set(r.tools):
        wide = grant.token_id
        grant = attenuate_grant(home, grant, tools=list(r.tools))
        supersede(home, wide)
    save_grant(home, grant)
    return grant


# The org chart ----------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class RoleState:
    """One role as it stands now: its record, its live grant, and what the grant serves on the store."""

    crew: str
    key: str
    record: Mapping[str, Any]
    grant: Grant | None
    status: str
    scope: CompiledScope | None = None
    region: Region | None = None
    served: frozenset[str] = frozenset()
    unserved: str | None = None  # why the walker serves this role nothing now (region.open_region's refusal)

    @property
    def agent(self) -> str:
        return str(self.record["agent"])

    @property
    def tokens(self) -> tuple[str, ...]:
        return tuple(self.grant.token.chain) if self.grant is not None else ()


def served(store: Store, home: Home, scope: CompiledScope) -> tuple[Region, frozenset[str]]:
    """The stored region of ``scope`` and the members the walker serves from it: the stored members
    (``region.open_region``, its rule and member digests checked), less what a fence keeps out of them
    (``region.fences_for``) and what the sync has withdrawn. The same functions, in the same order, as
    the walker's ``_attach`` and ``_set_hidden``."""
    stored, members = region.open_region(store, scope)
    fenced = region.fences_for(store, scope) & members
    withdrawn = region.withdrawn_ids(store, home) & members
    return stored, members - fenced - withdrawn


def states(home: Home, store: Store, rec: Mapping[str, Any]) -> list[RoleState]:
    out: list[RoleState] = []
    for key, role in sorted(rec["roles"].items()):
        grant, status = _live(home, role)
        if grant is None or status == "invalid" or grant.store_id != store.meta.store_id:
            out.append(RoleState(str(rec["name"]), key, role, None, status if grant is None else "invalid"))
            continue
        scope = compile_scope(grant.scope(), store.schema)
        try:
            stored, members = served(store, home, scope)
        except RegionError as e:  # the walker refuses to open this region, so it serves the role nothing
            out.append(RoleState(str(rec["name"]), key, role, grant, status, scope, unserved=str(e)))
            continue
        out.append(RoleState(str(rec["name"]), key, role, grant, status, scope, stored, members))
    return out


@dataclass
class Chart:
    """One crew's part of the org chart, as nodes and links with their properties."""

    crew: dict[str, Any] = field(default_factory=dict)
    roles: dict[str, dict[str, Any]] = field(default_factory=dict)
    data: dict[tuple[str, str], dict[str, Any]] = field(default_factory=dict)
    tools: set[str] = field(default_factory=set)
    models: set[str] = field(default_factory=set)
    may_use: dict[tuple[str, str], dict[str, Any]] = field(default_factory=dict)
    may_read: dict[tuple[str, str, str], dict[str, Any]] = field(default_factory=dict)
    reports: set[tuple[str, str]] = field(default_factory=set)
    uses_model: set[tuple[str, str]] = field(default_factory=set)
    model_budgets: dict[tuple[str, str], dict[str, Any]] = field(default_factory=dict)  # USES_MODEL's props

    def canonical(self) -> str:
        body: dict[str, Any] = {
            "crew": self.crew,
            "roles": self.roles,
            "data": sorted([list(k), v] for k, v in self.data.items()),
            "tools": sorted(self.tools),
            "models": sorted(self.models),
            "may_use": sorted([list(k), v] for k, v in self.may_use.items()),
            "may_read": sorted([list(k), v] for k, v in self.may_read.items()),
            "reports": sorted(self.reports),
            "uses_model": sorted(self.uses_model),
        }
        if self.model_budgets:  # left out when empty, so a chart without budgets reads as it always has
            body["model_budgets"] = sorted([list(k), v] for k, v in self.model_budgets.items())
        return json.dumps(body, sort_keys=True)


def _ms(ts: float) -> int:
    return round(ts * 1000)


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, UTC).replace(microsecond=0).isoformat()


def _links(scope: CompiledScope) -> list[str]:
    """The scope's links as ``TYPE>`` (followed out of a node), ``TYPE<`` (into it)."""
    return sorted(f"{t}{'>' if d == 'out' else '<'}" for t, d in scope.edges)


def expected(rec: Mapping[str, Any], roles: Sequence[RoleState]) -> Chart:
    """The chart the record and the live grants say this crew has."""
    c = Chart()
    name = str(rec["name"])
    c.crew = {
        "name": name,
        "framework": rec["framework"],
        "folder": rec["folder"],
        "digest": rec["digest"],
        "store": rec["store"],
    }
    for s in roles:
        role = s.record
        props: dict[str, Any] = {
            "crew": name,
            "name": s.key,
            "agent": s.agent,
            "role": role.get("role") or "",
            "goal": role.get("goal") or "",
            "status": s.status,
            "tasks": list(role.get("tasks") or []),
            "tokens": list(s.tokens),
        }
        if s.grant is not None:
            props["grant"] = s.grant.token_id
        c.roles[s.key] = props
        if role.get("reports_to"):
            c.reports.add((s.key, str(role["reports_to"])))
        if role.get("llm"):
            c.models.add(str(role["llm"]))
            c.uses_model.add((s.key, str(role["llm"])))
        g = s.grant
        if g is None:
            continue
        expires = {"grant": g.token_id, "expires": _iso(g.expires_at), "expires_ms": _ms(g.expires_at)}
        budget = g.budget  # the budget the verified token pins, never the crew file's
        for tool in g.tools:
            c.tools.add(tool)
            allowed = budget.tools.get(tool) if budget is not None else None
            c.may_use[(s.key, tool)] = dict(expires) | (tool_budget_props(allowed) if allowed else {})
        if budget is not None and budget.model is not None:
            m = budget.model
            c.models.add(m.name)
            c.uses_model.add((s.key, m.name))
            c.model_budgets[(s.key, m.name)] = model_budget_props(m)
        if s.scope is None or s.region is None:
            continue
        sc, rg = s.scope, s.region
        key = (str(rec["store"]), rg.id)
        start = region.visible_start(rg, s.served)
        data: dict[str, Any] = {
            "store": key[0],
            "region": rg.id,
            "members": len(s.served),
            "stored": rg.members,
            "members_digest": rg.members_digest,
            "rule_digest": rg.rule_digest,
            "labels": sorted(sc.labels),
            "links": _links(sc),
        }
        if start is not None:
            data["start"] = list(start)
        if rg.depth is not None:
            data["depth"] = rg.depth
        c.data[key] = data
        limits = sc.limits
        read = {
            **expires,
            "scope": sc.id,
            "scope_digest": g.scope_digest,
            "max_hops_per_session": limits.max_hops_per_session,
            "max_items_per_session": limits.max_items_per_session,
            "max_chars_per_session": limits.max_chars_per_session,
            "max_items_per_call": limits.max_items_per_call,
        }
        if sc.depth is not None:
            read["depth"] = sc.depth
        c.may_read[(s.key, key[0], rg.id)] = read
    return c


def _found(db: Ledger, crew: str) -> Chart:
    """The chart the ledger holds for ``crew`` now."""
    c = Chart()
    for r in db.run("MATCH (c:Crew {name: $crew}) RETURN c {.*} AS c, labels(c) AS l", {"crew": crew}):
        c.crew = dict(r["c"]) | ({"_labels": r["l"]} if r["l"] != ["Crew"] else {})
    for r in db.run("MATCH (r:Role {crew: $crew}) RETURN r {.*} AS r, labels(r) AS l", {"crew": crew}):
        props = dict(r["r"])
        if r["l"] != ["Role"]:
            props["_labels"] = r["l"]
        c.roles[str(props.get("name"))] = props
    rows = db.run(
        "MATCH (r:Role {crew: $crew})-[x]->(b) "
        "RETURN r.name AS role, type(x) AS type, x {.*} AS x, labels(b) AS to, b {.*} AS b",
        {"crew": crew},
    )
    for r in rows:
        role, kind, to, b, x = str(r["role"]), r["type"], r["to"], dict(r["b"]), dict(r["x"])
        if kind == "IN_CREW" and to == ["Crew"] and b.get("name") == crew and not x:
            continue
        if kind == "MAY_USE_TOOL" and to == ["Tool"]:
            c.tools.add(str(b.get("name")))
            c.may_use[(role, str(b.get("name")))] = x
        elif kind == "MAY_READ_DATA" and to == ["Data"]:
            key = (str(b.get("store")), str(b.get("region")))
            c.data[key] = b
            c.may_read[(role, *key)] = x
        elif kind == "REPORTS_TO" and to == ["Role"] and b.get("crew") == crew and not x:
            c.reports.add((role, str(b.get("name"))))
        elif kind == "USES_MODEL" and to == ["Model"]:
            c.models.add(str(b.get("name")))
            c.uses_model.add((role, str(b.get("name"))))
            if x:
                c.model_budgets[(role, str(b.get("name")))] = x
        elif kind == "SUPERVISES" and to == ["Role"] and b.get("crew") == crew and not x:
            pass  # checked below against REPORTS_TO, once every link is read
        else:
            c.reports.add(("!stray", f"{role}-{kind}->{to}"))
    # Every REPORTS_TO has its SUPERVISES, and nothing else points at a role of this crew.
    sup = {
        (str(r["a"]), str(r["b"]))
        for r in db.run(
            "MATCH (a:Role {crew: $crew})-[:SUPERVISES]->(b:Role {crew: $crew}) "
            "RETURN a.name AS a, b.name AS b",
            {"crew": crew},
        )
    }
    if sup != {(b, a) for a, b in c.reports if not a.startswith("!")}:
        c.reports.add(("!supervises", json.dumps(sorted(sup))))
    stray_in = db.run(
        "MATCH (a)-[x]->(r:Role {crew: $crew}) WHERE NOT (type(x) IN ['REPORTS_TO', 'SUPERVISES'] "
        "AND a:Role AND a.crew = $crew) RETURN count(x) AS n",
        {"crew": crew},
    )[0]["n"]
    if stray_in:
        c.reports.add(("!stray-in", str(stray_in)))
    return c


_WRITE = (
    "MATCH (r:Role {crew: $crew}) DETACH DELETE r",
    "MATCH (c:Crew {name: $crew}) DETACH DELETE c",
    "CREATE (c:Crew) SET c = $crew_props",
    "UNWIND $roles AS row CREATE (r:Role) SET r = row WITH r MATCH (c:Crew {name: $crew}) "
    "CREATE (r)-[:IN_CREW]->(c)",
    "UNWIND $tools AS name MERGE (:Tool {name: name})",
    "UNWIND $models AS name MERGE (:Model {name: name})",
    "UNWIND $data AS row MERGE (d:Data {store: row.store, region: row.region}) SET d = row",
    "UNWIND $may_use AS row MATCH (r:Role {crew: $crew, name: row.role}) MATCH (t:Tool {name: row.tool}) "
    "CREATE (r)-[x:MAY_USE_TOOL]->(t) SET x = row.props",
    "UNWIND $may_read AS row MATCH (r:Role {crew: $crew, name: row.role}) "
    "MATCH (d:Data {store: row.store, region: row.region}) "
    "CREATE (r)-[x:MAY_READ_DATA]->(d) SET x = row.props",
    "UNWIND $reports AS row MATCH (a:Role {crew: $crew, name: row.role}) "
    "MATCH (b:Role {crew: $crew, name: row.boss}) CREATE (a)-[:REPORTS_TO]->(b), (b)-[:SUPERVISES]->(a)",
    "UNWIND $uses AS row MATCH (r:Role {crew: $crew, name: row.role}) MATCH (m:Model {name: row.llm}) "
    "CREATE (r)-[x:USES_MODEL]->(m) SET x = row.props",
    "MATCH (n) WHERE (n:Tool OR n:Data OR n:Model) AND NOT EXISTS { MATCH (:Role)-[]->(n) } DETACH DELETE n",
)


def _write(db: Ledger, chart: Chart) -> None:
    params = {
        "crew": chart.crew["name"],
        "crew_props": chart.crew,
        "roles": list(chart.roles.values()),
        "tools": sorted(chart.tools),
        "models": sorted(chart.models),
        "data": [chart.data[k] for k in sorted(chart.data)],
        "may_use": [{"role": r, "tool": t, "props": p} for (r, t), p in sorted(chart.may_use.items())],
        "may_read": [
            {"role": r, "store": s, "region": g, "props": p}
            for (r, s, g), p in sorted(chart.may_read.items())
        ],
        "reports": [{"role": a, "boss": b} for a, b in sorted(chart.reports)],
        "uses": [
            {"role": a, "llm": m, "props": chart.model_budgets.get((a, m), {})}
            for a, m in sorted(chart.uses_model)
        ],
    }
    with db.transaction():
        for cypher in _WRITE:
            db.run(cypher, params)


@dataclass(frozen=True)
class Refreshed:
    crews: tuple[str, ...]  # the crews whose chart was (re)written
    path: Path


def chart_path(home: Home, ledger_file: str | Path | None = None) -> Path:
    """Where the org chart lives: the ledger, beside the receipts it is joined with."""
    return Path(ledger_file) if ledger_file is not None else ledger.default_path(home)


def refresh(
    home: Home, store: Store, crews: Sequence[Mapping[str, Any]], ledger_file: str | Path | None = None
) -> Refreshed:
    """Make the ledger's chart of each crew equal what its record, its live grants and the store say now:
    read it back, compare, and write it again only where it differs."""
    path = chart_path(home, ledger_file)
    want = {str(rec["name"]): expected(rec, states(home, store, rec)) for rec in crews}
    stale: list[str] = []
    if path.exists():
        with _open(path, read_only=True) as db:
            for name, chart in want.items():
                if _found(db, name).canonical() != chart.canonical():
                    stale.append(name)
    else:
        stale = list(want)
    if stale:
        with _open(path, read_only=False) as db:
            for name, body in CONSTRAINTS.items():
                db.run(f"CREATE CONSTRAINT {name} IF NOT EXISTS {body}")
            for name in stale:
                _write(db, want[name])
    return Refreshed(tuple(stale), path)


@contextmanager
def _open(path: Path, *, read_only: bool) -> Iterator[Ledger]:
    try:
        db = Ledger.open(path, read_only=read_only)
    except LedgerError as e:
        raise CrewError(str(e)) from e
    try:
        yield db
    finally:
        db.close()


def run_ledger(
    path: Path, template: str, params: Mapping[str, Any]
) -> tuple[list[dict[str, Any]], Statement]:
    """Run a statement on the ledger, read only, as the text it prints: values written in."""
    text = inline(template, params)
    try:
        rows = ledger.query(path, text)
    except LedgerError as e:
        raise CrewError(f"The ledger refused a crew query ({_short(e)}).") from e
    return rows, Statement("ledger", text)


def run_store(
    store: Store, template: str, params: Mapping[str, Any]
) -> tuple[list[dict[str, Any]], Statement]:
    """Run a statement on the store, as the text it prints."""
    text = inline(template, params)
    try:
        rows = store.run(text)
    except relate.Error as e:  # pragma: no cover - every statement here is tested on Relate
        raise CrewError(f"The store refused a crew query ({_short(e)}).") from e
    return rows, Statement("store", text)


Runner = Callable[[str, Mapping[str, Any]], tuple[list[dict[str, Any]], Statement]]


def _in_pieces(
    run: Runner,
    template: str,
    params: Mapping[str, Any],
    keys: Sequence[str],
    order: Callable[[dict[str, Any]], Any] | None = None,
) -> tuple[list[dict[str, Any]], list[Statement]]:
    """Run ``template`` once per piece of the lists ``params[k]`` for each ``k`` in ``keys``, never with a
    list longer than ``idlist.MAX_IN_LIST`` (Relate takes a minute for one id past 65,536), and return the
    rows with the statement of every piece, each with its values written in.

    A list that fits runs as one statement, exactly as before. Longer lists run once per piece, and with
    two lists once per pair of pieces, so every row that matches the whole lists is returned by exactly
    one piece (a name or id given twice is sent once, as ``IN`` counts it once). That holds for a
    statement whose rows depend only on the row they describe (a crew's role, a region's members grouped
    on that region), as each one here does. The rows of the pieces are then put in the statement's own
    ``ORDER BY`` through ``order``, a key; the sort is stable."""
    rows: list[dict[str, Any]] = []
    statements: list[Statement] = []
    for pieces in itertools.product(*(list(chunks(list(dict.fromkeys(params[k])))) for k in keys)):
        got, st = run(template, {**params, **{k: list(p) for k, p in zip(keys, pieces, strict=True)}})
        rows.extend(got)
        statements.append(st)
    if order is not None and len(statements) > 1:
        rows.sort(key=order)
    return rows, statements


def _as_one(statements: Sequence[Statement]) -> Statement:
    """The statements of the pieces as the one a caller prints. One piece is that statement itself. With
    more, each piece follows a comment line that numbers it, so every piece still pastes as it is."""
    if len(statements) == 1:
        return statements[0]
    n = len(statements)
    text = "\n".join(f"// piece {i} of {n}\n{st.text}" for i, st in enumerate(statements, 1))
    return Statement(statements[0].graph, text)


# Choosing crews and roles ---------------------------------------------------------------------------------


def crews_on(home: Home, store: Store, crew: str | None = None) -> list[dict[str, Any]]:
    """The crews imported on this store (or the one named), refusing a name the home does not know."""
    found = [r for r in records(home) if r["store"] == store.meta.store_id]
    if crew is not None:
        found = [r for r in found if r["name"] == crew]
        if not found:
            raise CrewError(f"No crew {crew} was imported on this store: run edgewise crew import <folder>.")
    if not found:
        raise CrewError("No crew was imported on this store yet: run edgewise crew import <folder>.")
    return found


def store_of(home: Home, crew: str | None) -> Path:
    """The store a crew was imported on, for commands run without --store."""
    recs = [r for r in records(home) if crew in (None, r["name"])]
    paths = sorted({str(r.get("store_path")) for r in recs if r.get("store_path")})
    if not paths:
        raise CrewError("No crew was imported in this home yet: run edgewise crew import <folder>.")
    if len(paths) > 1:
        raise CrewError("This home has crews on more than one store: pick one with --store.")
    return Path(paths[0])


def find_role(recs: Sequence[Mapping[str, Any]], role: str) -> tuple[Mapping[str, Any], str]:
    hits = [(rec, role) for rec in recs if role in rec["roles"]]
    if not hits:
        names = ", ".join(sorted(k for rec in recs for k in rec["roles"]))
        raise CrewError(f"No role {role} in the crew: the roles are {names}.")
    if len(hits) > 1:
        raise CrewError(f"More than one crew has a role {role}: pick one with --crew.")
    return hits[0]


# Show ---------------------------------------------------------------------------------------------------

SHOW = """\
MATCH (c:Crew)<-[:IN_CREW]-(r:Role) WHERE c.name IN $crews
OPTIONAL MATCH (r)-[:REPORTS_TO]->(boss:Role)
OPTIONAL MATCH (r)-[g:MAY_READ_DATA]->(d:Data)
OPTIONAL MATCH (r)-[:USES_MODEL]->(m:Model)
RETURN c.name AS crew, r.name AS role, r.agent AS agent, boss.name AS reports_to, r.status AS grant,
       COLLECT { MATCH (r)-[:MAY_USE_TOOL]->(t:Tool) RETURN t.name ORDER BY t.name } AS tools,
       d.members AS nodes, d.labels AS labels, g.max_items_per_session AS items,
       g.max_chars_per_session AS chars, g.max_hops_per_session AS hops,
       substring(g.expires, 0, 10) AS expires, m.name AS llm
ORDER BY crew, role"""


def show(path: Path, crews: Sequence[str]) -> tuple[list[dict[str, Any]], Statement]:
    rows, statements = _in_pieces(
        lambda template, params: run_ledger(path, template, params),
        SHOW,
        {"crews": list(crews)},
        ("crews",),
        lambda r: (r["crew"], r["role"]),
    )
    return rows, _as_one(statements)


# Who can read ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Reader:
    crew: str
    role: str
    agent: str
    status: str
    region: str
    depth: int | None = None
    path: str | None = None  # the shortest allowed path from a start node, for a node
    count: int | None = None  # how many of the label's or project's nodes it reads (a node: 1 or 0)
    held: int = 0  # of those the stored region links to, how many a fence or the sync holds back
    ids: frozenset[str] = field(default=frozenset(), repr=False)  # the nodes it reads

    @property
    def active(self) -> bool:
        return self.status == "active"


@dataclass(frozen=True)
class ReadersOf:
    kind: Literal["node", "label", "project"]
    target: str
    total: int  # 1 for a node; the label's or project's nodes in the store
    readers: tuple[Reader, ...]
    others: tuple[str, ...]  # roles of the crews whose region does not reach it
    statements: tuple[Statement, ...]
    unserved: tuple[tuple[str, str], ...] = ()  # (role, why): the walker serves these roles nothing now


SIGHTINGS = """\
MATCH (g:EwRegion)-[s:SEES]->(n:$$label {_id: $id}) WHERE g.id IN $regions
RETURN g.id AS region, s.depth AS depth ORDER BY region"""

ROLES_FOR = """\
MATCH (c:Crew)<-[:IN_CREW]-(r:Role)-[:MAY_READ_DATA]->(d:Data {store: $store})
WHERE c.name IN $crews AND d.region IN $regions
RETURN c.name AS crew, r.name AS role, r.agent AS agent, r.status AS grant, d.region AS region
ORDER BY crew, role"""

LABEL_MEMBERS = """\
MATCH (g:EwRegion)-[:SEES]->(n:$$label) WHERE g.id IN $regions
RETURN g.id AS region, collect(n._id) AS ids ORDER BY region"""

LABEL_TOTAL = "MATCH (n:$$label) RETURN count(n) AS nodes"

PROJECT_MEMBERS = """\
MATCH (g:EwRegion)-[:SEES]->(n) WHERE g.id IN $regions
OPTIONAL MATCH (n)-[:IN_PROJECT]->(p:Project)
OPTIONAL MATCH (n)-[:DECIDED_IN|FIXES|COMMENT_ON]->(:Ticket)-[:IN_PROJECT]->(q:Project)
WITH g, n, coalesce(p._id, q._id) AS home WHERE n._id = $project OR home = $project
RETURN g.id AS region, collect(DISTINCT n._id) AS ids ORDER BY region"""

PROJECT_TOTAL = """\
MATCH (n) OPTIONAL MATCH (n)-[:IN_PROJECT]->(p:Project)
OPTIONAL MATCH (n)-[:DECIDED_IN|FIXES|COMMENT_ON]->(:Ticket)-[:IN_PROJECT]->(q:Project)
WITH n, coalesce(p._id, q._id) AS home WHERE n._id = $project OR home = $project
RETURN count(DISTINCT n) AS nodes"""


def _label_template(template: str, label: str) -> str:
    return template.replace("$$label", _ident(label))


def _exists(store: Store, node_id: str) -> bool:
    label = store.schema.label_of(node_id)
    if label is None:
        return False
    rows = store.run(f"MATCH (n:{_ident(label)} {{_id: $id}}) RETURN 1 AS one LIMIT 1", {"id": node_id})
    return bool(rows)


def resolve_target(store: Store, target: str) -> tuple[Literal["node", "label", "project"], str]:
    """What the owner named: a node id (``Ticket:QRY-12``), a label (``Ticket``) or a project key
    (``QRY``)."""
    if ":" in target:
        if not _exists(store, target):
            raise CrewError(f"There is no node {target} in this store (ids look like Ticket:QRY-12).")
        return "node", target
    if target in store.schema.labels:
        return "label", target
    if "Project" in store.schema.labels and _exists(store, f"Project:{target}"):
        return "project", f"Project:{target}"
    raise CrewError(
        f"{target} is not a node id, a label or a project key of this store (try Ticket:QRY-12, Ticket or "
        "QRY)."
    )


def who_can_read(
    home: Home,
    store: Store,
    crews: Sequence[Mapping[str, Any]],
    target: str,
    ledger_file: str | Path | None = None,
) -> ReadersOf:
    """The roles whose region reaches ``target``. For a node: each role whose grant's region sees it, with
    the shortest allowed path from a start node, which is ``region.who_can_see`` read through the org
    chart (so it equals ``edgewise who-can-see`` for every node). For a label or a project: per role, how
    many of its nodes the role reads, after fences and the sync."""
    path = chart_path(home, ledger_file)
    refresh(home, store, crews, path)
    kind, ident = resolve_target(store, target)
    all_states = [s for rec in crews for s in states(home, store, rec)]
    regions = sorted({s.region.id for s in all_states if s.region is not None})
    names = [str(rec["name"]) for rec in crews]
    statements: list[Statement] = []
    readers: list[Reader] = []
    by_region: dict[str, list[RoleState]] = {}
    for s in all_states:
        if s.region is not None:
            by_region.setdefault(s.region.id, []).append(s)

    def roles_of(seen: Sequence[str]) -> list[dict[str, Any]]:
        rows, pieces = _in_pieces(
            lambda template, params: run_ledger(path, template, params),
            ROLES_FOR,
            {"store": store.meta.store_id, "crews": names, "regions": sorted(seen)},
            ("crews", "regions"),
            lambda r: (r["crew"], r["role"]),
        )
        statements.extend(pieces)
        return rows

    if kind == "node":
        label = store.schema.label_of(ident) or "?"
        rows, pieces = _in_pieces(
            lambda template, params: run_store(store, template, params),
            _label_template(SIGHTINGS, label),
            {"id": ident, "regions": regions},
            ("regions",),
            lambda r: r["region"],
        )
        statements.extend(pieces)
        linked = {str(r["region"]): {ident} for r in rows}
        scopes = {s.region.id: s.scope for s in all_states if s.region is not None and s.scope is not None}
        # region.who_can_see, the function behind `edgewise who-can-see`: the links above, less a region
        # whose link a fence or the sync holds back, with the path from a start node.
        sightings = {x.region.id: x for x in region.who_can_see(store, ident, scopes, home=home)}
    else:
        if kind == "label":
            rows, pieces = _in_pieces(
                lambda template, params: run_store(store, template, params),
                _label_template(LABEL_MEMBERS, ident),
                {"regions": regions},
                ("regions",),
                lambda r: r["region"],
            )
            statements.extend(pieces)
            tot, st2 = run_store(store, _label_template(LABEL_TOTAL, ident), {})
        else:
            rows, pieces = _in_pieces(
                lambda template, params: run_store(store, template, params),
                PROJECT_MEMBERS,
                {"regions": regions, "project": ident},
                ("regions",),
                lambda r: r["region"],
            )
            statements.extend(pieces)
            tot, st2 = run_store(store, PROJECT_TOTAL, {"project": ident})
        statements.append(st2)
        linked = {str(r["region"]): {str(i) for i in r["ids"]} for r in rows if r["ids"]}
        sightings = {}
    total = 1 if kind == "node" else int(tot[0]["nodes"]) if tot else 0
    for row in roles_of(list(linked)) if linked else []:
        rid = str(row["region"])
        s = next(x for x in by_region[rid] if x.key == row["role"] and x.crew == row["crew"])
        reads = frozenset(linked[rid] & s.served)
        sight = sightings.get(rid)
        readers.append(
            Reader(
                str(row["crew"]),
                str(row["role"]),
                str(row["agent"]),
                str(row["grant"]),
                rid,
                depth=sight.depth if sight is not None else None,
                path=sight.path.text() if sight is not None and sight.path is not None else None,
                count=len(reads),
                held=len(linked[rid] - s.served),
                ids=reads,
            )
        )
    named = {(r.crew, r.role) for r in readers if r.count}
    others = tuple(sorted(s.key for s in all_states if (s.crew, s.key) not in named))
    unserved = tuple((s.key, s.unserved) for s in all_states if s.unserved is not None)
    return ReadersOf(kind, ident, total, tuple(readers), others, tuple(statements), unserved)


# Can: the pre-dispatch check --------------------------------------------------------------------------


@dataclass(frozen=True)
class Verdict:
    crew: str
    role: str
    agent: str
    tool: str
    node: str
    gate: str  # ALLOW or DENY: Ratchet's decision on the tool, as the walker's gate makes it
    reason: str  # its reason code
    exists: bool
    linked: bool  # the stored region links to the node
    held: bool  # a fence or the sync holds it back from the region
    depth: int | None
    chart: bool  # what the org chart's Cypher says
    statements: tuple[Statement, ...]
    unserved: str | None = None  # why the walker serves this role nothing now

    @property
    def served(self) -> bool:
        return self.exists and self.linked and not self.held

    @property
    def allowed(self) -> bool:
        """The gate's answer: Ratchet allows the tool, and the node is one the walker serves."""
        return self.gate == "ALLOW" and self.served

    @property
    def agrees(self) -> bool:
        return self.chart == self.allowed


class _ScratchHome(Home):
    """The owner's home with its audit log moved to a scratch file: the gate runs unchanged, and the line
    it writes for a check the owner made is not mistaken for a call the agent made."""

    def __init__(self, home: Home, scratch: Path) -> None:
        super().__init__(home.root)
        self._scratch = scratch

    @property
    def audit_path(self) -> Path:
        return self._scratch / "audit.jsonl"


def gate_decision(home: Home, grant: Grant, tool: str, node: str) -> tuple[str, str]:
    """Ratchet's decision for ``tool`` under ``grant``, made by ``grants.Gate.authorize``: the walker's
    own gate, with the role's identity, the scope pins the gate adds and the revocation list. Its audit
    line goes to a scratch log, which is read back, so the decision printed is the line the gate wrote."""
    identity = load_agent(home, grant.agent)
    with tempfile.TemporaryDirectory(prefix="edgewise-crew-can-") as tmp:
        scratch = _ScratchHome(home, Path(tmp))
        decision = Gate(scratch, grant, identity, grant.store_id).authorize(tool, {"node": node})
        lines = ledger.read_chain(scratch.audit_path)
    written = lines[-1] if lines else {}
    said = str(written.get("decision", "ALLOW" if decision.allowed else "DENY"))
    return said, str(written.get("reason_code", decision.reason_code))


CAN = """\
MATCH (r:Role {crew: $crew, name: $role})-[g:MAY_READ_DATA]->(d:Data {store: $store})
RETURN r.status = 'active' AND EXISTS { MATCH (r)-[:MAY_USE_TOOL]->(:Tool {name: $tool}) } AS may_call,
       d.region AS region"""

SEES = """\
MATCH (:EwRegion {id: $region})-[s:SEES]->(n:$$label {_id: $id})
RETURN s.depth AS depth"""


def can(
    home: Home,
    store: Store,
    crews: Sequence[Mapping[str, Any]],
    role: str,
    tool: str,
    node: str,
    ledger_file: str | Path | None = None,
) -> Verdict:
    """May ``role`` call ``tool`` on ``node``? The gate decides: Ratchet on the tool (``gate_decision``)
    and the walker's member set on the node (``served``). The org chart's answer is computed too, from
    its own Cypher, and ``Verdict.agrees`` says whether the two match."""
    if not re.fullmatch(r"[a-z_]{1,40}", tool):
        raise CrewError(f"{tool!r} is not a tool name (the tools are {', '.join(KNOWN_TOOLS)}).")
    path = chart_path(home, ledger_file)
    refresh(home, store, crews, path)
    rec, key = find_role(crews, role)
    s = next(x for x in states(home, store, rec) if x.key == key)
    statements: list[Statement] = []
    rows, st = run_ledger(
        path, CAN, {"crew": s.crew, "role": key, "store": store.meta.store_id, "tool": tool}
    )
    statements.append(st)
    exists = _exists(store, node)
    linked = held = False
    depth = None
    if s.grant is None:
        gate, reason = "DENY", "NO_GRANT"
    else:
        gate, reason = gate_decision(home, s.grant, tool, node)
    if exists and s.region is not None:
        label = store.schema.label_of(node) or "?"
        sees, st2 = run_store(store, _label_template(SEES, label), {"region": s.region.id, "id": node})
        statements.append(st2)
        linked = bool(sees)
        depth = sees[0]["depth"] if sees else None
        held = linked and node not in s.served
    chart = bool(rows) and bool(rows[0]["may_call"]) and exists and linked and not held
    return Verdict(
        s.crew,
        key,
        s.agent,
        tool,
        node,
        gate,
        reason,
        exists,
        linked,
        held,
        depth,
        chart,
        tuple(statements),
        s.unserved,
    )


def deny_words(reason: str) -> str:
    return DENIED.get(reason, {"NO_GRANT": "the role holds no working grant"}.get(reason, reason.lower()))


# Drift: granted against exercised ---------------------------------------------------------------------

DRIFT = """\
MATCH (c:Crew)<-[:IN_CREW]-(r:Role)-[g:MAY_READ_DATA]->(d:Data)
WHERE c.name IN $crews
CALL (r) {
  OPTIONAL MATCH (r)-[:MAY_USE_TOOL]->(t:Tool)
  RETURN collect(t.name) AS tools_granted
}
CALL (r, d) {
  OPTIONAL MATCH (w:Walk {agent: r.agent, store: d.store})-[s:STEP]->(e:Step)
  WHERE w.grant IN r.tokens AND s.ts >= $since
  RETURN count(DISTINCT w) AS questions, count(e) AS calls, count(e.error) AS refused,
         collect(DISTINCT e.tool) AS tools_called
}
CALL (r, d) {
  OPTIONAL MATCH (w:Walk {agent: r.agent, store: d.store})-[s:STEP]->(e:Step)
  WHERE w.grant IN r.tokens AND s.ts >= $since
  UNWIND coalesce(e.nodes, []) + coalesce(e.edge_from, []) + coalesce(e.edge_to, []) AS seen
  RETURN count(DISTINCT seen) AS nodes_seen, collect(DISTINCT split(seen, ':')[0]) AS labels_seen
}
CALL (r, d) {
  OPTIONAL MATCH (w:Walk {agent: r.agent, store: d.store})-[s:STEP]->(e:Step)
  WHERE w.grant IN r.tokens AND s.ts >= $since
  UNWIND coalesce(e.edge_type, []) AS link
  RETURN collect(DISTINCT link) AS links_followed
}
CALL (r) {
  OPTIONAL MATCH (x:Entry {decision: 'DENY', agent: r.agent})
  WHERE x.grant IN r.tokens AND x.ts >= $since
  RETURN count(x) AS denied, collect(DISTINCT x.tool) AS tools_denied
}
RETURN c.name AS crew, r.name AS role, r.agent AS agent, d.members AS region, nodes_seen,
       d.labels AS labels_granted, labels_seen,
       [l IN d.labels WHERE NOT l IN labels_seen] AS labels_unused,
       [l IN d.links | substring(l, 0, size(l) - 1)] AS links_granted, links_followed,
       tools_granted, tools_called, [t IN tools_granted WHERE NOT t IN tools_called] AS tools_unused,
       questions, calls, refused, denied, tools_denied
ORDER BY crew, role"""


@dataclass(frozen=True)
class RoleDrift:
    crew: str
    role: str
    row: Mapping[str, Any]  # the drift statement's row
    used: ratchet.Used | None = None
    proposal: ratchet.Proposal | None = None
    note: str | None = None  # why there is no proposal, when there is none


@dataclass(frozen=True)
class Drift:
    since: str
    roles: tuple[RoleDrift, ...]
    statements: tuple[Statement, ...]
    synced: int  # chain entries the sync added before the query (0 for --ledger-only)


def since_ms(since: str) -> int:
    window = ratchet.parse_since(since)
    return int((ratchet.now() - window).timestamp() * 1000)


def _tool_order(tool: str) -> tuple[int, str]:
    return (KNOWN_TOOLS.index(tool) if tool in KNOWN_TOOLS else len(KNOWN_TOOLS), tool)


def drift_rows(path: Path, crews: Sequence[str], since: str) -> tuple[list[dict[str, Any]], Statement]:
    """The one statement: every role's granted policy beside what its receipts show it exercised."""
    rows, statements = _in_pieces(
        lambda template, params: run_ledger(path, template, params),
        DRIFT,
        {"crews": list(crews), "since": since_ms(since)},
        ("crews",),
        lambda r: (r["crew"], r["role"]),
    )
    st = _as_one(statements)
    for r in rows:
        for k in ("labels_seen", "labels_unused", "links_followed"):
            r[k] = sorted(r[k] or [])
        for k in ("tools_granted", "tools_called", "tools_unused", "tools_denied"):
            r[k] = sorted(r[k] or [], key=_tool_order)
        r["links_granted"] = sorted(set(r["links_granted"] or []))
    return rows, st


def drift(
    home: Home,
    store: Store,
    store_path: Path,
    crews: Sequence[Mapping[str, Any]],
    since: str = "30d",
    ledger_file: str | Path | None = None,
) -> Drift:
    """Granted against exercised, per role: mirror the chain into the ledger and check it, as ``edgewise
    ratchet`` does; refresh the org chart; run the one drift statement; then, per role, the ratchet's own
    narrower grant from the same receipts (``ratchet.calls`` and ``ratchet.propose``, unchanged)."""
    path = chart_path(home, ledger_file)
    window = ratchet.parse_since(since)
    try:
        synced = ledger.sync(home, [store_path], path)
        mirror = ledger.check(home, path)
    except LedgerError as e:
        raise CrewError(str(e)) from e
    if not mirror.ok:
        raise CrewError(
            f"The ledger disagrees with the audit chain ({mirror.problem}), so drift will not read it. "
            "Run: edgewise audit verify"
        )
    refresh(home, store, crews, path)
    rows, st = drift_rows(path, [str(r["name"]) for r in crews], since)
    by_role = {(str(r["crew"]), str(r["role"])): r for r in rows}
    out: list[RoleDrift] = []
    for rec in crews:
        for s in states(home, store, rec):
            row = by_role.get((s.crew, s.key))
            if row is None:
                out.append(RoleDrift(s.crew, s.key, {}, note=f"its grant is {s.status}, so it reads nothing"))
                continue
            if s.grant is None:
                out.append(RoleDrift(s.crew, s.key, row, note="it holds no grant"))
                continue
            found = ratchet.calls(path, s.grant, ratchet.now() - window)
            try:
                proposal = ratchet.propose(store, s.grant.scope(), found)
            except (ratchet.NarrowingError, RegionError, ScopeError) as e:
                out.append(RoleDrift(s.crew, s.key, row, note=_short(e)))
                continue
            out.append(RoleDrift(s.crew, s.key, row, proposal.used, proposal))
    return Drift(since, tuple(out), (st,), synced.added)


def drift_from_ledger(path: Path, crews: Sequence[str] | None, since: str) -> Drift:
    """Granted against exercised from a ledger file alone: no home, no store, no sync and no model, for a
    ledger copied from the machine a crew runs on. The chart and the receipts are read as the file holds
    them; nothing is checked against the chain or the grants, and no narrower grant is proposed (that
    needs the store)."""
    if not path.exists():
        raise CrewError(f"There is no ledger at {path}.")
    if crews is None:
        names, _ = run_ledger(path, "MATCH (c:Crew) RETURN c.name AS name ORDER BY name", {})
        crews = [str(r["name"]) for r in names]
    if not crews:
        raise CrewError(
            f"The ledger at {path} holds no org chart: run edgewise crew import where it was made."
        )
    rows, st = drift_rows(path, crews, since)
    out = tuple(RoleDrift(str(r["crew"]), str(r["role"]), r) for r in rows)
    return Drift(since, out, (st,), 0)


# Budgets: what each pinned budget allows, against what the receipts spent -------------------------------
#
# Each call counts as the walker's guard counts it (budgets.BudgetGuard): a RESULT receipt under the role's
# token chain (for a model pool, the chains of every role on that pool), in the sliding window that ends
# now, except a call the budget itself refused (reason OVER_BUDGET), which never ran. A call the gate
# refused (DENY) never ran either and is not a RESULT. Characters are the receipt's own.

BUDGET_TOOLS = """\
MATCH (c:Crew)<-[:IN_CREW]-(r:Role)-[u:MAY_USE_TOOL]->(t:Tool)
WHERE c.name IN $crews AND (u.max_calls IS NOT NULL OR u.hours IS NOT NULL)
CALL (r, u, t) {
  OPTIONAL MATCH (x:Entry)
  WHERE x.decision = 'RESULT' AND x.tool = t.name AND x.grant IN r.tokens AND x.reason <> 'OVER_BUDGET'
    AND x.ts > $now - u.per_ms
  WITH x ORDER BY x.ts DESC
  RETURN count(x) AS used, collect(x.ts) AS newest
}
CALL (r, u, t) {
  OPTIONAL MATCH (x:Entry)
  WHERE x.decision = 'RESULT' AND x.tool = t.name AND x.grant IN r.tokens AND x.reason = 'OVER_BUDGET'
    AND x.ts > $now - coalesce(u.per_ms, 86400000)
    AND (x.error STARTS WITH $calls_said + t.name + $calls_said_after
         OR x.error STARTS WITH $hours_said + t.name + $hours_said_after)
  RETURN count(x) AS refused
}
WITH c, r, u, t, used, newest, refused,
     toInteger(substring(u.hours, 0, 2)) * 60 + toInteger(substring(u.hours, 3, 2)) AS opens,
     toInteger(substring(u.hours, 6, 2)) * 60 + toInteger(substring(u.hours, 9, 2)) AS closes
RETURN c.name AS crew, r.name AS role, t.name AS tool, u.max_calls AS max_calls, u.per AS per,
       u.hours AS hours, used,
       CASE WHEN used >= u.max_calls THEN newest[u.max_calls - 1] + u.per_ms ELSE null END AS next_ms,
       CASE
         WHEN u.hours IS NULL THEN true
         WHEN opens < closes THEN $minute >= opens AND $minute < closes
         ELSE $minute >= opens OR $minute < closes
       END AS in_hours,
       refused
ORDER BY crew, role, tool"""

BUDGET_MODELS = """\
MATCH (c:Crew)<-[:IN_CREW]-(r:Role)-[m:USES_MODEL]->(model:Model)
WHERE c.name IN $crews AND m.pool IS NOT NULL
WITH c, model, m.pool AS pool, m.max_calls AS max_calls, m.max_chars AS max_chars, m.per AS per,
     m.per_ms AS per_ms, r ORDER BY r.name
WITH c, model, pool, max_calls, max_chars, per, per_ms, collect(r.name) AS roles,
     reduce(acc = [], t IN collect(r.tokens) | acc + t) AS tokens
CALL (tokens, per_ms) {
  OPTIONAL MATCH (x:Entry)
  WHERE x.decision = 'RESULT' AND x.grant IN tokens AND x.reason <> 'OVER_BUDGET' AND x.ts > $now - per_ms
  RETURN count(x) AS calls, coalesce(sum(x.chars), 0) AS chars
}
CALL (tokens, per_ms) {
  OPTIONAL MATCH (x:Entry)
  WHERE x.decision = 'RESULT' AND x.grant IN tokens AND x.reason = 'OVER_BUDGET' AND x.ts > $now - per_ms
    AND x.error STARTS WITH $model_said
  RETURN count(x) AS refused
}
RETURN c.name AS crew, pool, model.name AS model, roles, calls, max_calls, chars, max_chars, per, refused
ORDER BY crew, pool"""

# The org chart idea's own question: which roles share a tool that some role has used up. Usage is joined
# to the budget on MAY_USE_TOOL, and the tool node to every other role granted it.
SHARED_OVER_BUDGET = """\
MATCH (c:Crew)<-[:IN_CREW]-(r:Role)-[u:MAY_USE_TOOL]->(t:Tool)
WHERE c.name IN $crews AND u.max_calls IS NOT NULL
CALL (r, u, t) {
  OPTIONAL MATCH (x:Entry)
  WHERE x.decision = 'RESULT' AND x.tool = t.name AND x.grant IN r.tokens AND x.reason <> 'OVER_BUDGET'
    AND x.ts > $now - u.per_ms
  RETURN count(x) AS used
}
WITH c, r, u, t, used WHERE used >= u.max_calls
OPTIONAL MATCH (other:Role)-[:MAY_USE_TOOL]->(t) WHERE other <> r AND other.crew IN $crews
WITH c, r, u, t, used, other ORDER BY other.crew, other.name
RETURN c.name AS crew, r.name AS role, t.name AS tool, used, u.max_calls AS max_calls, u.per AS per,
       collect(CASE WHEN other.crew = c.name THEN other.name ELSE other.crew + '/' + other.name END)
         AS shared_with
ORDER BY crew, tool, role"""


@dataclass(frozen=True)
class Budgets:
    now: float  # the moment every window ends at (epoch seconds)
    tools: tuple[dict[str, Any], ...]  # BUDGET_TOOLS's rows
    pools: tuple[dict[str, Any], ...]  # BUDGET_MODELS's rows
    shared: tuple[dict[str, Any], ...]  # SHARED_OVER_BUDGET's rows
    statements: tuple[Statement, ...]
    synced: int  # chain entries the sync added before the queries


def budget_params(crews: Sequence[str], now: float) -> dict[str, Any]:
    """The values the budget statements are written with: the crews, now in epoch milliseconds (as the
    ledger's ``Entry.ts``), the minute of the UTC day now falls in, and how the guard's refusals start
    (``budgets.SAID_*``), so a tool row counts only its own refusals (calls, hours) and a pool row only
    the model's (model_calls, model_chars)."""
    calls_said, calls_said_after = SAID_CALLS.split("{tool}")
    hours_said, hours_said_after = SAID_HOURS.split("{tool}")
    return {
        "crews": list(crews),
        "now": round(now * 1000),
        "minute": int(now % 86400 // 60),
        "calls_said": calls_said,
        "calls_said_after": calls_said_after,
        "hours_said": hours_said,
        "hours_said_after": hours_said_after,
        "model_said": SAID_MODEL,
    }


def budgets(
    home: Home,
    store: Store,
    store_path: Path,
    crews: Sequence[Mapping[str, Any]],
    ledger_file: str | Path | None = None,
    now: float | None = None,
) -> Budgets:
    """Each pinned budget against the receipts: mirror the chain into the ledger and check it (as
    ``drift`` does), refresh the org chart from the grants, then run the budget statements on it."""
    import time

    at = time.time() if now is None else now
    path = chart_path(home, ledger_file)
    try:
        synced = ledger.sync(home, [store_path], path)
        mirror = ledger.check(home, path)
    except LedgerError as e:
        raise CrewError(str(e)) from e
    if not mirror.ok:
        raise CrewError(
            f"The ledger disagrees with the audit chain ({mirror.problem}), so budgets will not read it. "
            "Run: edgewise audit verify"
        )
    refresh(home, store, crews, path)
    names = [str(r["name"]) for r in crews]
    params = budget_params(names, at)
    found: list[list[dict[str, Any]]] = []
    statements: list[Statement] = []
    for template, order in (
        (BUDGET_TOOLS, lambda r: (r["crew"], r["role"], r["tool"])),
        (BUDGET_MODELS, lambda r: (r["crew"], r["pool"])),
        (SHARED_OVER_BUDGET, lambda r: (r["crew"], r["tool"], r["role"])),
    ):
        rows, pieces = _in_pieces(lambda t, p: run_ledger(path, t, p), template, params, ("crews",), order)
        found.append(rows)
        statements.append(_as_one(pieces))
    return Budgets(at, tuple(found[0]), tuple(found[1]), tuple(found[2]), tuple(statements), synced.added)


def budget_lines(home: Home, store: Store, crews: Sequence[Mapping[str, Any]]) -> list[str]:
    """One line per role whose live grant pins a budget, read from the verified grant."""
    return [
        f"{s.key}: {budget_words(s.grant.budget)}"
        for rec in crews
        for s in states(home, store, rec)
        if s.grant is not None and s.grant.budget is not None
    ]


def proposal_words(p: ratchet.Proposal) -> list[str]:
    """What the ratchet would take away, in a few short phrases."""
    if p.new is None:
        return [p.reason]
    old, new = p.old, p.new
    out = [f"{len(p.after):,} of {len(p.before):,} nodes"]
    labels = [label for label in old.labels if label not in new.labels]
    if labels:
        out.append(f"drop {', '.join(labels)}")
    gone = sorted(link_pairs(old) - link_pairs(new))
    if gone:
        out.append("stop following " + ", ".join(f"{t} ({'out' if d == 'out' else 'in'})" for t, d in gone))
    if old.region is not None and new.region is not None:
        starts = [s for s in old.region.start if s not in new.region.start]
        if starts:
            out.append(f"start only from {', '.join(new.region.start)}")
        if new.region.depth != old.region.depth:
            out.append(f"depth {old.region.depth} to {new.region.depth}")
    return out


# Config to paste --------------------------------------------------------------------------------------------


def serve_args(store_path: str | Path, grant_file: str | Path, home: Home) -> list[str]:
    return ["serve", "--store", str(store_path), "--grant", str(grant_file), "--home", str(home.root)]


def _py(value: Any) -> str:
    return json.dumps(value)


def crewai_config(key: str, role: Mapping[str, Any], args: Sequence[str], layout: str | None = "yaml") -> str:
    """CrewAI's MCP support for one role: ``MCPServerAdapter`` over ``StdioServerParameters`` (crewAI docs,
    mcp/stdio.mdx; crewai_tools/adapters/mcp_adapter.py). A classic crew's agent comes from its
    ``config/agents.yaml`` entry; a JSON-first crew's is built in code with the role, goal and backstory
    of its ``agents/<name>.jsonc``."""
    var = re.sub(r"\W", "_", key)
    body = ",\n".join(f"        {_py(a)}" for a in args)
    head = f"# {key}: {role.get('role') or key}\n"
    if layout == "jsonc":
        head += (
            "from crewai import Agent\n"
            "from crewai_tools import MCPServerAdapter\n"
            "from mcp import StdioServerParameters\n\n"
        )
        fields = "".join(f"        {k}={_py(role.get(k) or '')},\n" for k in ("role", "goal", "backstory"))
        make = f"    {var} = Agent(\n{fields}        tools={var}_tools,\n    )\n"
    else:
        head += (
            "from pathlib import Path\n\n"
            "import yaml\n"
            "from crewai import Agent\n"
            "from crewai_tools import MCPServerAdapter\n"
            "from mcp import StdioServerParameters\n\n"
            "# In a @CrewBase class this is self.agents_config.\n"
            'agents_config = yaml.safe_load(Path("config/agents.yaml").read_text())\n'
        )
        make = f"    {var} = Agent(config=agents_config[{_py(key)}], tools={var}_tools)\n"
    return (
        f"{head}{var}_edgewise = StdioServerParameters(\n"
        '    command="edgewise",\n'
        f"    args=[\n{body},\n    ],\n)\n"
        f"with MCPServerAdapter({var}_edgewise) as {var}_tools:\n"
        f"{make}"
    )


def langgraph_config(key: str, role: Mapping[str, Any], args: Sequence[str]) -> str:
    """LangGraph's MCP support for one role: a ``MultiServerMCPClient`` connection over stdio
    (langchain-mcp-adapters README; langchain_mcp_adapters/client.py)."""
    name = f"edgewise-{key}"
    var = re.sub(r"\W", "_", key)
    body = ",\n".join(f"                {_py(a)}" for a in args)
    return (
        f"# {key}: {role.get('role') or key}\n"
        "from langchain_mcp_adapters.client import MultiServerMCPClient\n\n"
        "client = MultiServerMCPClient(\n"
        "    {\n"
        f"        {_py(name)}: {{\n"
        '            "command": "edgewise",\n'
        f'            "args": [\n{body},\n            ],\n'
        '            "transport": "stdio",\n'
        "        },\n"
        "    }\n"
        ")\n"
        f"{var}_tools = await client.get_tools(server_name={_py(name)})\n"
    )


def autogen_config(key: str, role: Mapping[str, Any], args: Sequence[str]) -> str:
    """AutoGen's MCP support for one role: an ``McpWorkbench`` over ``StdioServerParams`` handed to the
    agent (autogen-ext 0.7.5, ``autogen_ext.tools.mcp``). The model client is OpenAI's, with the model the
    crew names: swap in the one your team uses."""
    var = re.sub(r"\W", "_", key)
    body = ",\n".join(f"        {_py(a)}" for a in args)
    fields = "".join(
        f"        {k}={_py(role[f])},\n"
        for k, f in (("description", "role"), ("system_message", "goal"))
        if role.get(f)
    )
    return (
        f"# {key}: {role.get('role') or key}\n"
        "from autogen_agentchat.agents import AssistantAgent\n"
        "from autogen_ext.models.openai import OpenAIChatCompletionClient\n"
        "from autogen_ext.tools.mcp import McpWorkbench, StdioServerParams\n\n"
        f"{var}_edgewise = StdioServerParams(\n"
        '    command="edgewise",\n'
        f"    args=[\n{body},\n    ],\n"
        "    read_timeout_seconds=60,\n)\n"
        f"async with McpWorkbench(server_params={var}_edgewise) as {var}_workbench:\n"
        f"    {var} = AssistantAgent(\n"
        f"        {_py(var)},\n"
        f"        model_client=OpenAIChatCompletionClient(model={_py(role.get('llm') or 'gpt-4o')}),\n"
        f"        workbench={var}_workbench,\n"
        f"{fields}"
        "    )\n"
    )


def autogen_configs(home: Home, rec: Mapping[str, Any]) -> Iterable[tuple[str, str]]:
    """Per role: its key and its AutoGen block."""
    for key, role in sorted(rec["roles"].items()):
        yield key, autogen_config(key, role, serve_args(rec["store_path"], role["grant_file"], home))


def configs(home: Home, rec: Mapping[str, Any]) -> Iterable[tuple[str, str, str]]:
    """Per role: its key, its CrewAI block and its LangGraph block (AutoGen's is ``autogen_configs``)."""
    for key, role in sorted(rec["roles"].items()):
        args = serve_args(rec["store_path"], role["grant_file"], home)
        yield (
            key,
            crewai_config(key, role, args, rec.get("layout", "yaml")),
            langgraph_config(key, role, args),
        )


# Small helpers for the CLI --------------------------------------------------------------------------------


def expires_words(expires_at: float, now: datetime | None = None) -> str:
    left = datetime.fromtimestamp(expires_at, UTC) - (now or datetime.now(UTC))
    if left <= timedelta(0):
        return "expired"
    days = left.days
    if days >= 2:
        return f"{days} days left"
    hours = int(left.total_seconds() // 3600)
    return f"{hours} hours left" if hours >= 1 else "under an hour left"
