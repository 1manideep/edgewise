"""Demo links: one public MCP link per demo agent, from a manifest, over the invented world.

    # deploy/demo-links.toml
    [links.owner]
    scope = "../scopes/open.toml"
    brief = true                  # optional: the grant allows brief too, and the link shows it

Each link name is its own secret, on purpose: the world behind it is invented. Scope paths are relative to
the manifest. Grants are issued fresh at every start, into a Home that lives only as long as the process.
A link that would show a node the store fences off is refused first, as ``edgewise host`` refuses one
(``hosted.check_public``), so a manifest of world v1's scopes cannot serve world v2's private project.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

from ..grants import Home, grant_for_store
from ..hosted import check_public
from ..mcp_server import Links
from ..scope import Scope

LINK_NAME = re.compile(r"[a-z][a-z0-9-]{1,31}")
GRANT_TTL_SECONDS = 30 * 24 * 3600  # an instance kept warm may live for weeks; each start renews


@dataclass(frozen=True)
class DemoLink:
    name: str
    scope: Path
    note: str = ""
    brief: bool = False


def load_manifest(path: Path) -> list[DemoLink]:
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    rows = data.get("links")
    if not isinstance(rows, dict) or not rows:
        raise ValueError(f"{path}: no [links.<name>] tables")
    out: list[DemoLink] = []
    for name, row in rows.items():
        if not LINK_NAME.fullmatch(name):
            raise ValueError(f"{path}: link name {name!r} must be lowercase letters, digits and hyphens")
        if not isinstance(row, dict) or not isinstance(row.get("scope"), str):
            raise ValueError(f"{path}: link {name!r} needs a scope path")
        scope = (path.parent / row["scope"]).resolve()
        if not scope.is_file():
            raise ValueError(f"{path}: link {name!r}: no scope file at {scope}")
        brief = row.get("brief", False)
        if not isinstance(brief, bool):
            raise ValueError(f"{path}: link {name!r}: brief must be true or false")
        out.append(DemoLink(name, scope, str(row.get("note", "")), brief))
    return out


def prepare_demo(home: Home, store: Path, links: list[DemoLink]) -> dict[str, str]:
    """Issue a grant per demo link and register the link, once ``check_public`` passes every link.
    Returns name -> path."""
    check_public(store, {link.name: Scope.load(link.scope) for link in links})
    registry = Links(home)
    paths: dict[str, str] = {}
    for link in links:
        agent = f"demo-{link.name}"
        grant = grant_for_store(
            home, store, agent=agent, scope_path=link.scope, ttl_seconds=GRANT_TTL_SECONDS, brief=link.brief
        )
        registry.add(home.grant_path(agent, grant.scope_id, grant.store_id), secret=link.name)
        paths[link.name] = f"/mcp/{link.name}"
    return paths
