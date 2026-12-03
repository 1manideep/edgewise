"""Arms E and B on world v2: the Edgewise tools behind one adapter (docs/specs/bench-v2.md section 4).

Both arms are built by ``make_arm`` and the engine's ``EdgewiseArm``, so they measure exactly the tools
the MCP server publishes. The adapter only swaps the base prompt for the v2 one (followed by the
server's own instructions, as an MCP client shows them) and checks every result names its items.

Arm E walks the shared store under the crew region (``bench/v2/scope-crew.toml``): the seven crew
projects, minus everything whose home is Leadership, written as the rule's ``[region.exclude]``. Arm B
walks the same store with nothing hidden (``bench/v2/scope-open.toml``), so the boundary's effect can be
told apart from the tools'.

The boundary is checked before every conversation of arm E (section 3.5). The bench computes the crew
set itself, from the world and never from the engine, and compares it with the region the engine
stored and the walker loads. A region with any private node in it, or any node that is not in the
world, refuses to run. A region smaller than the crew set runs, and the manifest and the report state
how many crew nodes it does not reach, and which.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any, Final

from ..demo.generate_v2 import KEYS, build_world, private_ids, world_json
from ..mcp_server import instructions_for
from ..region import RegionError, open_region
from ..scope import Scope, compile_scope
from ..store import Store
from .arms import Arm, EdgewiseArm, ToolOutcome, ToolSpec, edgewise_tool_specs, make_arm
from .v2 import BASE_PROMPT

OPEN_SCOPE = Path("bench/v2/scope-open.toml")
CREW_SCOPE = Path("bench/v2/scope-crew.toml")
E_BOUNDARY: Final = "region"  # the only boundary bench v2 runs or counts
SHOWN = 10  # ids named in a refusal, at most


def protocol(tools: list[ToolSpec]) -> str:
    """Which Edgewise protocol the server publishes: "brief" has brief and no walk, "v2" has walk, "v1"
    has neighbors and next_hop."""
    names = {t.name for t in tools}
    if "brief" in names and "walk" not in names:
        return "brief"
    return "v2" if "walk" in names else "v1"


class EdgewiseV2Arm(Arm):
    """Arm E or B: ``make_arm``'s Edgewise arm with the v2 base prompt."""

    def __init__(
        self,
        name: str,
        store_path: Path,
        scope_path: Path,
        tools: list[ToolSpec] | None,
        profile: str = "full",
    ) -> None:
        self.inner = make_arm(
            name, store_path, {name: scope_path}, tools or edgewise_tool_specs(profile), profile
        )
        self.name = name
        self.profile = profile
        self.scope_id = self.inner.scope_id
        self.system = BASE_PROMPT + "\n\n" + instructions_for(profile)
        self.tools = self.inner.tools
        self.boundary: Boundary | None = None

    def brief_once(self, question: str) -> ToolOutcome:
        """``brief`` as its own question, for arm P (see ``EdgewiseArm.brief_once``)."""
        if not isinstance(self.inner, EdgewiseArm):
            raise TypeError("only an Edgewise arm can brief")
        return self._keep_ids(self.inner.brief_once(question))

    def call(self, name: str, args: dict[str, Any]) -> ToolOutcome:
        return self._keep_ids(self.inner.call(name, args))

    @staticmethod
    def _keep_ids(outcome: ToolOutcome) -> ToolOutcome:
        outcome.nodes = [n for n in outcome.nodes if isinstance(n.get("id"), str) and ":" in n["id"]]
        return outcome

    def close(self) -> None:
        self.inner.close()


# The crew boundary, defined by the bench (spec section 3.5) ---------------------------------------------


class BoundaryError(RuntimeError):
    """Arm E's region is not inside the crew set, or cannot be read: arm E refuses to run."""


@cache
def crew_set(seed: int = 7) -> tuple[frozenset[str], frozenset[str]]:
    """The crew set and the private set of world v2, from the world alone: every node whose home is
    Leadership is private (``private_ids``), and every other node is crew."""
    data = world_json(build_world(seed))
    every = frozenset(f"{label}:{row[KEYS[label]]}" for label, rows in data["nodes"].items() for row in rows)
    private = private_ids(data)
    return every - private, private


@dataclass(frozen=True)
class Boundary:
    """The region the engine stored for arm E, held against the bench's own crew set."""

    region: str
    members: int
    crew: int
    private_inside: tuple[str, ...]  # members whose home is Leadership: any one refuses the run
    unknown: tuple[str, ...]  # members that are not nodes of the world: any one refuses the run
    missing: tuple[str, ...]  # crew nodes the region does not reach: reported, never refused

    @property
    def ok(self) -> bool:
        return not self.private_inside and not self.unknown

    def refusal(self) -> str:
        parts = []
        if self.private_inside:
            parts.append(f"{len(self.private_inside)} private node(s) ({_some(self.private_inside)})")
        if self.unknown:
            parts.append(f"{len(self.unknown)} node(s) that are not in the world ({_some(self.unknown)})")
        return f"arm E refuses to run: the crew region {self.region} holds " + " and ".join(parts)

    def record(self) -> dict[str, Any]:
        """What the manifest keeps: the counts, and every crew node the region does not reach."""
        return {
            "region": self.region,
            "members": self.members,
            "crew": self.crew,
            "private_inside": len(self.private_inside),
            "unknown": len(self.unknown),
            "missing": len(self.missing),
            "missing_ids": list(self.missing),
        }


def _some(ids: tuple[str, ...]) -> str:
    more = f" and {len(ids) - SHOWN} more" if len(ids) > SHOWN else ""
    return ", ".join(ids[:SHOWN]) + more


def check_boundary(store_path: Path, scope_path: Path = CREW_SCOPE, *, seed: int = 7) -> Boundary:
    """Compare the region stored for ``scope_path`` with the crew set of the world at ``seed``.

    The members are read exactly as the walker reads them (``open_region``: the rule digest must match
    the scope's, and the links the count and digest on the region node), so the check sees what arm E
    will walk."""
    crew, private = crew_set(seed)
    with Store.open(store_path, read_only=True) as store:
        scope = compile_scope(Scope.load(scope_path), store.schema)
        try:
            found, members = open_region(store, scope)
        except RegionError as e:
            raise BoundaryError(f"arm E refuses to run: {e}") from e
    return Boundary(
        region=found.id,
        members=len(members),
        crew=len(crew),
        private_inside=tuple(sorted(members & private)),
        unknown=tuple(sorted(members - crew - private)),
        missing=tuple(sorted(crew - members)),
    )


def make_edgewise_arm(
    name: str,
    *,
    store: Path,
    crew_scope: Path = CREW_SCOPE,
    open_scope: Path = OPEN_SCOPE,
    tools: list[ToolSpec] | None = None,
    profile: str = "full",
) -> EdgewiseV2Arm:
    """Arm B on the open scope, or arm E on the crew region once its boundary check passes.

    Building the arm issues its grant, which stores the region first if the store does not have it
    (the engine computes it from the rule). The check then reads that stored region. A failed check
    closes the arm and raises ``BoundaryError``."""
    if name == "B":
        return EdgewiseV2Arm("B", store, open_scope, tools, profile)
    if name != "E":
        raise ValueError(f"not an Edgewise arm: {name}")
    arm = EdgewiseV2Arm("E", store, crew_scope, tools, profile)
    try:
        boundary = check_boundary(store, crew_scope)
        if not boundary.ok:
            raise BoundaryError(boundary.refusal())
    except BaseException:
        arm.close()
        raise
    arm.boundary = boundary
    return arm
