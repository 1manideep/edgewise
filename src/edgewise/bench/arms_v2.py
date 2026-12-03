"""The five arms of bench v2, built by name (docs/specs/bench-v2.md section 4).

F, A and R come from ``make_arm``; E and B from the Edgewise adapter. Every arm gets the same base
prompt; E and B add the Edgewise server's own instructions after it.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .arm_edgewise_v2 import CREW_SCOPE, OPEN_SCOPE, make_edgewise_arm
from .arms import Arm, ToolSpec, make_arm
from .v2 import BASE_PROMPT

ARMS = ("F", "A", "R", "E", "B")
LABELS = {
    "F": "flat: search and read_item, no links",
    "A": "typical: search and read_item with links",
    "R": "Relate MCP: get_schema and read_cypher",
    "E": "Edgewise, crew region",
    "B": "Edgewise, nothing hidden",
}


@dataclass(frozen=True)
class ArmSetup:
    """Every arm reads ``store``. E walks it under ``crew_scope``'s region, B under ``open_scope``."""

    store: Path = Path("data/demo-v2.rl")
    crew_scope: Path = CREW_SCOPE
    open_scope: Path = OPEN_SCOPE
    edgewise_tools: tuple[ToolSpec, ...] | None = None
    edgewise_profile: str = "full"  # "brief": E and B get brief and answer only (mcp_server.PROFILES)


def make_v2_arm(name: str, setup: ArmSetup) -> Arm:
    if name in ("E", "B"):
        tools = list(setup.edgewise_tools) if setup.edgewise_tools is not None else None
        return make_edgewise_arm(
            name,
            store=setup.store,
            crew_scope=setup.crew_scope,
            open_scope=setup.open_scope,
            tools=tools,
            profile=setup.edgewise_profile,
        )
    if name not in ("F", "A", "R"):
        raise ValueError(f"no arm {name!r} in bench v2; the arms are {', '.join(ARMS)}")
    arm = make_arm(name, setup.store, {})
    arm.system = BASE_PROMPT
    return arm
