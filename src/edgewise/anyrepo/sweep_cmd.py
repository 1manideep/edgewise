"""``edgewise world github-leaks OWNER/NAME``: the leak sweep of a repository's world, with its control."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, NoReturn

import typer


def _fail(message: str) -> NoReturn:
    typer.echo(message, err=True)
    raise typer.Exit(1)


def register(world_app: typer.Typer) -> None:
    from . import sweep as sw

    @world_app.command("github-leaks")
    def leaks_command(
        repo: Annotated[str, typer.Argument(help="The repository, as OWNER/NAME.")],
        folder: Annotated[
            Path | None,
            typer.Option("--dir", help="The world folder (default: worlds/OWNER/NAME)."),
        ] = None,
        out: Annotated[Path | None, typer.Option("--json", help="Write the full report here.")] = None,
        summary: Annotated[
            Path | None, typer.Option(help="Write a short Markdown table per role here.")
        ] = None,
        max_targets: Annotated[
            int, typer.Option(help="Probe at most this many kept-out nodes per role.", min=0)
        ] = sw.MAX_TARGETS,
        max_boundary: Annotated[
            int, typer.Option(help="Probe at most this many boundary nodes per role.", min=0)
        ] = sw.MAX_BOUNDARY,
        max_links: Annotated[
            int, typer.Option(help="Links into the region per target that make the frontier.", min=0)
        ] = sw.MAX_LINKS,
        max_words: Annotated[
            int, typer.Option(help="Find at most this many single words per role.", min=0)
        ] = sw.MAX_WORDS,
        max_seeds: Annotated[
            int, typer.Option(help="Walk from at most this many seeds per role.", min=0)
        ] = sw.MAX_SEEDS,
        max_pairs: Annotated[
            int, typer.Option(help="Path between at most this many frontier pairs per role.", min=0)
        ] = sw.MAX_PAIRS,
        with_control: Annotated[
            bool, typer.Option("--control/--no-control", help="Also sweep the rules without their excludes.")
        ] = True,
    ) -> None:
        """Sweep every tool under every role grant of a repository's world; fail if a call reaches a node
        outside the role's region, or if the control shows the sweep cannot catch one."""
        import importlib.metadata
        import os
        import time
        from datetime import UTC, datetime

        from ..relate_world.leaks import LeakCheckError
        from .world import WorldDir, WorldError, check_repo

        try:
            check_repo(repo)
        except WorldError as e:
            _fail(str(e))
        world = WorldDir(folder) if folder is not None else WorldDir.for_repo(repo)
        if not world.store.is_file():
            _fail(f"{world.store}: no such store. Build it with: edgewise world github {repo}")
        caps = sw.Caps(
            max_targets=max_targets,
            max_boundary=max_boundary,
            max_links=max_links,
            max_words=max_words,
            max_seeds=max_seeds,
            max_pairs=max_pairs,
        )
        ran_at = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        load_before = os.getloadavg()[0]
        t0 = time.perf_counter()
        try:
            run = sw.check(world, caps=caps, with_control=with_control, log=typer.echo)
        except LeakCheckError as e:
            _fail(str(e))
        info = {
            "ran_at": ran_at,
            "seconds": round(time.perf_counter() - t0, 1),
            "load_average": f"{load_before:.0f} at the start, {os.getloadavg()[0]:.0f} at the end",
            "relate": importlib.metadata.version("relate-db"),
            "budget": caps.record(),
            "control": with_control,
            "model_calls": 0,
        }
        body = sw.report(run, repo=repo, info=info)
        for row in body["control"]:
            typer.echo(
                f"control, {row['role']} without its exclude: {row['calls']:,} calls, reached "
                f"{row['kept_out_reached']:,} of the {row['kept_out']:,} items its fence keeps out"
            )
        if out is not None:
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps(body, indent=2) + "\n", encoding="utf-8")
        if summary is not None:
            summary.parent.mkdir(parents=True, exist_ok=True)
            summary.write_text(sw.markdown(body), encoding="utf-8")
        for r in run.roles:
            for leak in (r.sweep.leaks if r.sweep is not None else [])[:20]:
                typer.echo(
                    f"LEAK {leak.role} {leak.tool} {leak.item} in the {leak.where}: {leak.call}", err=True
                )
        if not run.ok:
            _fail("; ".join(run.problems))
        typer.echo(
            f"no leaks: {body['totals']['calls']:,} calls under {len(run.roles)} role grants reached 0 nodes "
            "outside their regions"
        )
