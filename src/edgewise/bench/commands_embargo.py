"""The embargo sweep command. ``commands.register`` adds it to the ``edgewise bench`` group:

    edgewise bench embargo-sweep --out bench/results/embargo-relate-repo-2026-12-10

It sweeps every tool under the triage grant, the security reviewer's grant and a control, on a copy of
the relate world store, and writes ``results.json`` and ``report.md``. ``bench/relate-repo/EMBARGO.md``
says what it measures. No model is called and nothing leaves the machine.
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, NoReturn

import typer


def _fail(message: str) -> NoReturn:
    typer.echo(message, err=True)
    raise typer.Exit(1)


STORE = Path("data/relate-repo.rl")
TRIAGE = Path("scopes/relate/embargo/triage.toml")
REVIEWER = Path("scopes/relate/security-reviewer.toml")
MANIFEST = Path("data/relate-repo/manifest.json")
OUT = Path("bench/results/embargo-relate-repo-2026-12-10")


def register(bench_app: typer.Typer) -> None:
    @bench_app.command("embargo-sweep")
    def embargo_sweep_command(
        store: Annotated[
            Path, typer.Option(help="The relate world store. Only read; a copy is swept.")
        ] = STORE,
        triage: Annotated[Path, typer.Option(help="The triage grant.")] = TRIAGE,
        reviewer: Annotated[Path, typer.Option(help="The security reviewer's grant.")] = REVIEWER,
        manifest: Annotated[
            Path, typer.Option(help="The world's manifest, whose graph digest the store should have.")
        ] = MANIFEST,
        out: Annotated[Path, typer.Option("--out", help="Where results.json and report.md go.")] = OUT,
        workdir: Annotated[
            Path | None, typer.Option(help="Where the store's copy goes (default: a new temp folder).")
        ] = None,
        light_control: Annotated[
            bool,
            typer.Option("--light-control", help="Sweep the control without single words and seeds."),
        ] = False,
        max_words: Annotated[
            int | None, typer.Option(help="Find at most this many single words per grant (default: all).")
        ] = None,
        max_seeds: Annotated[
            int | None, typer.Option(help="Walk from at most this many seeds per grant (default: all).")
        ] = None,
        max_pairs: Annotated[
            int | None,
            typer.Option(help="Path between at most this many frontier pairs per grant (default: all)."),
        ] = None,
    ) -> None:
        """Sweep every tool under the triage grant (it must reach no embargoed advisory), the security
        reviewer's (it must reach every one) and a control without the triage fence (it must reach some)."""
        from ..relate_world.leaks import LeakCheckError
        from . import embargo as em

        try:
            result = em.run(
                store,
                workdir,
                triage_scope=triage,
                reviewer_scope=reviewer,
                manifest=manifest,
                light_control=light_control,
                max_words=max_words,
                max_seeds=max_seeds,
                max_pairs=max_pairs,
                log=typer.echo,
            )
        except (em.EmbargoError, LeakCheckError) as e:
            _fail(str(e))
        paths = em.write(result, out)
        typer.echo(em.headline(result))
        typer.echo(f"verdict: {result.verdict}; report in {paths['report']}")
        t = result.triage
        for leak in t.leaks[:20]:
            typer.echo(f"LEAK {leak.role} {leak.tool} {leak.item} in the {leak.where}: {leak.call}", err=True)
        for problem in result.region_problems:
            typer.echo(f"REGION {problem}", err=True)
        if result.verdict == "invalid":
            _fail("The control reached no advisory: the sweep cannot tell a fenced grant from an open one.")
        if t.leaks or result.region_problems:
            _fail("Triage reached a private item. Stop and treat this as a security finding.")
        if not result.triage_ok:
            _fail(
                f"The triage sweep could not return {len(t.unreached)} of its seeds again; it is incomplete."
            )
        if not result.reviewer_ok:
            _fail("The security reviewer could not reach every advisory.")
