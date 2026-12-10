"""The region fence command. ``commands.register`` adds it to the ``edgewise bench`` group:

    edgewise bench region-fence EXPORT.rl --store data/relate-repo.rl \\
        --scope scopes/relate/contributor.toml --world relate-repo --json fence.json

It proves an exported region (``edgewise export region``) is a fence: no private node, link, text form,
count or vector, and exactly the region, read directly, through Relate's own MCP server, byte by byte,
and through every Edgewise tool (``region_fence.py`` says how). It only reads the export and the store,
and exits 0 only when every check passes.
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, NoReturn

import typer


def _fail(message: str) -> NoReturn:
    typer.echo(message, err=True)
    raise typer.Exit(1)


MANIFEST = Path("data/relate-repo/manifest.json")
TOOLS = Path(".bench-tools")


def register(bench_app: typer.Typer) -> None:
    @bench_app.command("region-fence")
    def region_fence_command(
        export: Annotated[Path, typer.Argument(help="The exported region (.rl). Only read.")],
        store: Annotated[Path, typer.Option(help="The shared store it was exported from. Only read.")],
        scope: Annotated[Path, typer.Option(help="The scope file of the grant it was exported for.")],
        world: Annotated[str, typer.Option(help="The world: relate-repo or v2.")],
        json_out: Annotated[
            Path | None, typer.Option("--json", help="Write every count, form and provenance here.")
        ] = None,
        manifest: Annotated[
            Path | None,
            typer.Option(help="The world manifest whose region record must match (relate-repo default)."),
        ] = None,
        relate_tools: Annotated[
            Path, typer.Option(help="Relate 1.5.0's tools folder (edgewise bench install-relate).")
        ] = TOOLS,
        no_sweep: Annotated[bool, typer.Option("--no-sweep", help="Skip the leak sweep.")] = False,
        no_mcp: Annotated[
            bool, typer.Option("--no-mcp", help="Skip the check through Relate's server.")
        ] = False,
        no_raw: Annotated[bool, typer.Option("--no-raw", help="Skip the raw byte scan.")] = False,
        max_words: Annotated[
            int | None, typer.Option(help="Sweep: find at most this many single words (default: all).")
        ] = None,
        max_seeds: Annotated[
            int | None, typer.Option(help="Sweep: walk from at most this many seeds (default: all).")
        ] = None,
        max_pairs: Annotated[
            int | None, typer.Option(help="Sweep: path between at most this many pairs (default: all).")
        ] = None,
    ) -> None:
        """Prove an exported region is a fence: eight checks, each reported apart; exit 0 only on pass."""
        from . import region_fence as rf

        if manifest is None and world == "relate-repo" and MANIFEST.is_file():
            manifest = MANIFEST
        try:
            result = rf.run(
                export,
                store,
                scope,
                world,
                manifest=manifest,
                tools=relate_tools,
                sweep=not no_sweep,
                mcp=not no_mcp,
                raw=not no_raw,
                sweep_caps={"max_words": max_words, "max_seeds": max_seeds, "max_pairs": max_pairs},
                log=lambda m: typer.echo(m, err=True),
            )
        except rf.FenceError as e:
            _fail(str(e))
        if json_out is not None:
            rf.write_json(result, json_out)
        typer.echo(rf.summary(result))
        if not result.ok:
            raise typer.Exit(1)
