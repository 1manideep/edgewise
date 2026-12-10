"""``edgewise world github*``: any public GitHub repository as a store with role grants.

    edgewise world github OWNER/NAME          fetch, build the store, write and issue the role grants
    edgewise world github-leaks OWNER/NAME    every tool under every role grant, and the control
    edgewise world github-brief OWNER/NAME Q  the brief each role gets for a question

Each command lives in its own module; this one only registers them.
"""

from __future__ import annotations

import typer


def register(world_app: typer.Typer) -> None:
    from . import brief_cmd, build_cmd, sweep_cmd

    build_cmd.register(world_app)
    sweep_cmd.register(world_app)
    brief_cmd.register(world_app)
