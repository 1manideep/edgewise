"""The ``edgewise world github-brief`` command. ``commands.register`` adds it to the ``edgewise world``
group:

    edgewise world github-brief psf/requests "what does Session.mount do?" --width 80

The work is in ``brief``; this module reads the options and prints.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Annotated, NoReturn

import typer


def _fail(message: str) -> NoReturn:
    typer.echo(message, err=True)
    raise typer.Exit(1)


def _say(line: str) -> None:
    typer.echo(line, err=True)


def register(world_app: typer.Typer) -> None:
    @world_app.command("github-brief")
    def github_brief(
        repo: Annotated[
            str,
            typer.Argument(metavar="OWNER/NAME", help="The repository, as edgewise world github took it."),
        ],
        question: Annotated[str, typer.Argument(help="The question, as an agent would ask it.")],
        role: Annotated[
            str | None,
            typer.Option(
                help="One role, maintainer included (default: every role but the maintainer, whose view "
                "is the whole repository)."
            ),
        ] = None,
        folder: Annotated[
            Path | None,
            typer.Option(
                "--dir", help="The world folder (default: worlds/OWNER/NAME), or a folder holding it."
            ),
        ] = None,
        width: Annotated[
            int | None, typer.Option(min=1, help="Lay out for this many columns (default: the terminal's).")
        ] = None,
        as_json: Annotated[
            bool, typer.Option("--json", help="Print every role's briefs as one JSON document.")
        ] = False,
        home: Annotated[
            Path | None,
            typer.Option(
                help="Issue this run's grants in this Edgewise home and keep their receipts in its audit "
                "log (default: a temporary home, removed after)."
            ),
        ] = None,
    ) -> None:
        """The brief each role's agent is handed for a question, beside the whole repository's: the one
        the Claude Code hook attaches, with what the role was not handed marked. No model and no key."""
        from ..compare import use_color
        from ..grants import Home
        from . import brief

        try:
            result = brief.run(
                repo, question, role=role, folder=folder, home=Home(home) if home else None, say=_say
            )
        except brief.BriefError as e:
            _fail(str(e))
        if as_json:
            typer.echo(json.dumps(result.to_json(), indent=2, ensure_ascii=False))
            return
        color = use_color(sys.stdout)
        typer.echo(brief.render(result, width, color=color), color=color)
