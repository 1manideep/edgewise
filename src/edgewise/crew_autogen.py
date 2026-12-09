"""Reading an AutoGen team for ``edgewise crew import``.

AutoGen 0.4 and later saves a team as a declarative component: ``team.dump_component().model_dump(mode=
"json")``, the JSON AutoGen Studio imports and exports. Put that file beside ``edgewise-crew.toml`` as
``team.json`` (or name it with ``team = "<file>.json"`` in the mapping) and set ``framework = "autogen"``.
Checked against autogen-agentchat 0.7.5 (its dumps are the test fixtures).

The team file shapes the chart as follows. Nothing else in it is read::

    team component ``provider``      the team's kind (RoundRobinGroupChat, SelectorGroupChat, Swarm,
                                     MagenticOneGroupChat), kept where CrewAI keeps its layout
    participant ``config.name``      the role key (its Edgewise agent name is the key, lower-cased, with
                                     _ turned into -, unless the mapping says agent =)
    participant ``config.description``   Role.role (the participant's own, not its class description)
    participant ``config.system_message``  Role.goal, on one line
    participant ``config.model_client.config.model``   the llm of the role (USES_MODEL)
    tasks                            none: AutoGen has no tasks

A ``UserProxyAgent`` is a person, not an agent: it gets no role and no grant. A participant that is a
team or wraps one (``SocietyOfMindAgent``) is refused, since one grant cannot stand for a team. Every
other field is ignored. In particular no other ``model_client`` field is read or kept: AutoGen masks the
``api_key`` it dumps, and Edgewise would not copy it if it did not.

Every refusal is one sentence naming the participant and the fix.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .crew import KEY, TEAM_FILE, CrewError, _text

PERSON = "UserProxyAgent"
PROVIDER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*")


@dataclass(frozen=True)
class Team:
    """What the reader returns: what the CrewAI readers return (where, described, tasks, texts), the
    team's kind, and the names of the people (``UserProxyAgent``) that are not agents."""

    where: str
    described: dict[str, dict[str, Any]]
    tasks: dict[str, list[str]]
    texts: list[bytes]
    kind: str
    people: tuple[str, ...] = field(default=())


def team_file(root: Path, setting: Any) -> Path:
    """The file the mapping names with ``team =``, or ``team.json`` beside it."""
    if setting is not None and not (isinstance(setting, str) and setting.strip()):
        raise CrewError('team in edgewise-crew.toml must be a file name like "team.json": fix it.')
    return root / (str(setting).strip() if setting is not None else TEAM_FILE)


def _kind(provider: str) -> str:
    return provider.rsplit(".", 1)[-1]


def _provider(node: dict[str, Any], where: str, what: str) -> str:
    provider = node.get("provider")
    if not isinstance(provider, str) or not PROVIDER.fullmatch(provider):
        raise CrewError(
            f"{what} in {where} has no provider like autogen_agentchat.agents.AssistantAgent: fix it."
        )
    return provider


def read_team(root: Path, setting: Any = None) -> Team:
    """The agents of an AutoGen team file, and what the import says about the rest of it."""
    path = team_file(root, setting)
    where = path.name
    if not path.is_file():
        raise CrewError(
            f"There is no {where} beside {path.parent}: save the team with team.dump_component() and put "
            f"it there, or set team = in edgewise-crew.toml."
        )
    raw = path.read_bytes()
    try:
        top = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError) as e:
        raise CrewError(f"{where} is not valid JSON: save the team again with team.dump_component().") from e
    if (
        not isinstance(top, dict)
        or top.get("component_type") != "team"
        or not isinstance(top.get("config"), dict)
    ):
        raise CrewError(
            f"{where} is not an AutoGen team (it needs component_type team and a config): save it with "
            "team.dump_component()."
        )
    kind = _kind(_provider(top, where, "The team"))
    listed = top["config"].get("participants")
    if not isinstance(listed, list) or not listed:
        raise CrewError(f"The team in {where} has no participants: add its agents and import again.")
    described: dict[str, dict[str, Any]] = {}
    people: list[str] = []
    for n, part in enumerate(listed, 1):
        if not isinstance(part, dict) or not isinstance(part.get("config"), dict):
            raise CrewError(f"Participant {n} of {where} is not an agent component: fix it.")
        cfg = part["config"]
        key = cfg.get("name")
        if not isinstance(key, str) or not KEY.fullmatch(key):
            raise CrewError(
                f"Participant {n} of {where} needs a name of letters, digits and _ (AutoGen requires it): "
                "fix name."
            )
        provider = _provider(part, where, f"The participant {key}")
        if part.get("component_type") != "agent":
            raise CrewError(
                f"The participant {key} in {where} is a {str(part.get('component_type'))[:30]} component "
                f"({_kind(provider)}), not an agent: list its agents as participants instead."
            )
        if "team" in cfg or "participants" in cfg:
            raise CrewError(
                f"The participant {key} in {where} wraps a team ({_kind(provider)}): list the agents of "
                "that team as participants instead, and import again."
            )
        if key in described or key in people:
            raise CrewError(f"{where} has two participants named {key}: AutoGen needs the names to differ.")
        if _kind(provider) == PERSON:
            people.append(key)
            continue
        described[key] = _agent(key, cfg, where)
    if not described:
        raise CrewError(f"The team in {where} has no agents, only people: add an agent and import again.")
    return Team(where, described, {}, [raw], kind, tuple(people))


def _agent(key: str, cfg: dict[str, Any], where: str) -> dict[str, Any]:
    """The three things read from an agent: its description, its system message and its model's name."""
    out: dict[str, Any] = {}
    for field_, as_ in (("description", "role"), ("system_message", "goal")):
        value = cfg.get(field_)
        if value is not None and not isinstance(value, str):
            raise CrewError(f"{field_} of the participant {key} in {where} must be text: fix it.")
        out[as_] = value
    client = cfg.get("model_client")
    if client is not None:
        inner = client.get("config") if isinstance(client, dict) else None
        model = inner.get("model") if isinstance(inner, dict) else None
        if not isinstance(inner, dict) or (model is not None and not isinstance(model, str)):
            raise CrewError(
                f"model_client of the participant {key} in {where} must be a component whose config names "
                "a model: fix it."
            )
        out["llm"] = _text(model) or None
    return out
