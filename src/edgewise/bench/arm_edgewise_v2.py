"""Arms E and B on world v2: the Edgewise tools behind one adapter (docs/specs/bench-v2.md section 4).

Both arms are built by ``make_arm`` and the engine's ``EdgewiseArm``, so they measure exactly the tools
the MCP server publishes. The adapter only swaps the base prompt for the v2 one (followed by the
server's own instructions, as an MCP client shows them) and checks every result names its items.

The boundary of arm E has two modes:

* ``crew-store`` (today): E walks a store built from the same world without the private side. The
  store is the boundary. ``build_crew_store`` makes it; its digest goes into the manifest.
* ``region`` (after protocol v2 and regions merge from the engine branch): E walks the shared store
  under the crew region. Only this mode is ever counted. ``E_BOUNDARY`` switches it, in one place.

Arm B walks the shared store with nothing hidden, so the boundary's effect can be told apart from the
tools'.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

from ..demo.generate_v2 import KEYS, build_world, graph_digest, private_ids, world_json
from ..embed import Embedder
from ..graphio import Workspace, canonical, write_store
from ..mcp_server import INSTRUCTIONS
from ..schema import Schema
from .arms import Arm, ToolOutcome, ToolSpec, edgewise_tool_specs, make_arm
from .v2 import BASE_PROMPT

SCOPE = Path("bench/v2/scope-open.toml")
CREW_STORE = Path("data/demo-v2-crew.rl")

Boundary = Literal["crew-store", "region"]
E_BOUNDARY: Boundary = "crew-store"


def protocol(tools: list[ToolSpec]) -> str:
    """Which Edgewise protocol the server publishes: "v2" has walk, "v1" has neighbors and next_hop."""
    return "v2" if any(t.name == "walk" for t in tools) else "v1"


class EdgewiseV2Arm(Arm):
    """Arm E or B: ``make_arm``'s Edgewise arm with the v2 base prompt."""

    def __init__(self, name: str, store_path: Path, scope_path: Path, tools: list[ToolSpec] | None) -> None:
        self.inner = make_arm(name, store_path, {name: scope_path}, tools or edgewise_tool_specs())
        self.name = name
        self.scope_id = self.inner.scope_id
        self.system = BASE_PROMPT + "\n\n" + INSTRUCTIONS
        self.tools = self.inner.tools

    def call(self, name: str, args: dict[str, Any]) -> ToolOutcome:
        outcome = self.inner.call(name, args)
        outcome.nodes = [n for n in outcome.nodes if isinstance(n.get("id"), str) and ":" in n["id"]]
        return outcome

    def close(self) -> None:
        self.inner.close()


def make_edgewise_arm(
    name: str, *, store: Path, crew_store: Path, scope: Path = SCOPE, tools: list[ToolSpec] | None = None
) -> EdgewiseV2Arm:
    if name == "B":
        return EdgewiseV2Arm("B", store, scope, tools)
    if name != "E":
        raise ValueError(f"not an Edgewise arm: {name}")
    if E_BOUNDARY == "region":  # pragma: no cover - switched on when regions merge
        raise NotImplementedError("the crew region needs protocol v2 from the engine branch")
    return EdgewiseV2Arm("E", crew_store, scope, tools)


# The crew-only store ----------------------------------------------------------------------------------


def crew_workspace(seed: int = 7) -> Workspace:
    """World v2 without its private side: every private node and every link that touches one dropped."""
    world = build_world(seed)
    private = private_ids(world_json(world))
    ws = world.workspace
    nodes = {
        label: [row for row in rows if f"{label}:{row[KEYS[label]]}" not in private]
        for label, rows in ws.nodes.items()
    }
    edges = {
        rel: [(a, b) for a, b in pairs if a not in private and b not in private]
        for rel, pairs in ws.edges.items()
    }
    return Workspace(nodes=nodes, edges=edges)


def crew_digest(ws: Workspace) -> str:
    return graph_digest(canonical(ws.nodes, ws.edges, KEYS))


def build_crew_store(out: Path, schema: Schema, embedder: Embedder, seed: int = 7) -> str:
    """Write the crew-only store and return its graph digest."""
    ws = crew_workspace(seed)
    write_store(ws, out, schema, embedder, store_id=f"world-v2-crew-seed-{seed}")
    return crew_digest(ws)
