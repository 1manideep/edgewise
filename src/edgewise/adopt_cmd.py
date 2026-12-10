"""``edgewise adopt <store.rl>``: the command. What it reads and writes is in ``adopt.py``."""

from __future__ import annotations

import shlex
from pathlib import Path
from typing import Annotated

import typer


def _n(count: int, one: str, many: str | None = None) -> str:
    return f"{count:,} {one if count == 1 else many or one + 's'}"


def register(app: typer.Typer) -> None:
    @app.command("adopt")
    def adopt_command(
        store: Annotated[Path, typer.Argument(help="A Relate store (.rl) that Edgewise did not build.")],
        dry_run: Annotated[
            bool, typer.Option("--dry-run", help="Print what adopt would write, and write nothing.")
        ] = False,
        no_backup: Annotated[
            bool, typer.Option("--no-backup", help="Do not copy the store to <stem>.before-adopt.rl first.")
        ] = False,
    ) -> None:
        """Make a Relate store Edgewise did not build into one it can grant and serve: a schema read from
        its labels, an _id on each node it can key, and a starter scope beside it. No property, label or
        link the store already has is changed."""
        from .adopt import AdoptError, adopt, inspect

        try:
            plan = inspect(store)
        except AdoptError as e:
            typer.echo(str(e), err=True)
            raise typer.Exit(1) from None
        nodes = sum(lp.nodes for lp in plan.labels)
        typer.echo(
            f"adopt: {store}, {_n(len(plan.labels), 'label')}, {_n(nodes, 'node')}, "
            f"{_n(len(plan.links), 'relationship type')}, {_n(plan.link_count, 'link')}"
        )
        width = max(len(lp.label) for lp in plan.labels)
        for lp in plan.labels:
            head = f"  {lp.label:<{width}}  {_n(lp.nodes, 'node'):>12}"
            if lp.key is None:
                typer.echo(f"{head}  left out: {lp.why_out}")
                continue
            title = " + ".join(lp.title)
            out = f"; kept out of the starter scope: {lp.why_private}" if lp.why_private else ""
            typer.echo(f"{head}  key {lp.key}; title {title}{out}")
        for rel, count in sorted(plan.dropped_links.items()):
            typer.echo(f"  {rel}: {_n(count, 'link')} left out (an end is not a keyed label)")
        if plan.nothing_to_do:
            typer.echo(f"nothing to write: {store} is adopted and reads the same as when it was")
        else:
            verb = "would write" if dry_run else "writes"
            typer.echo(f"{verb} into {store}:")
            if plan.writes_store and not no_backup and not plan.backup.exists():
                typer.echo(f"  first a copy of it as it is: {plan.backup}")
            if plan.unstamped:
                first = next(lp for lp in plan.keyed)
                typer.echo(
                    f'  one _id property on each of {_n(plan.unstamped, "node")} (like "{first.label}:<its '
                    f'{first.key}>"); no property, label or link it has now is changed'
                )
            if plan.schema_changed:
                keyed = plan.keyed
                typer.echo(
                    f"  a uniqueness constraint on _id for {_n(len(keyed), 'label')} and "
                    f"{_n(sum(len(lp.search) for lp in keyed), 'keyword index', 'keyword indexes')}"
                )
                state = "a new" if plan.meta is None else "a new copy of its"
                typer.echo(
                    f"  {state} EdgewiseMeta node: the schema it read, the schema's digest, a store id"
                )
            for path in plan.files_to_write():
                what = "the schema adopt read" if path == plan.schema_file else "the starter scope"
                typer.echo(f"  beside it: {path} ({what})")
        if not dry_run and not plan.nothing_to_do:
            try:
                adopt(plan, backup=not no_backup)
            except AdoptError as e:
                typer.echo(str(e), err=True)
                raise typer.Exit(1) from None
            typer.echo("done")
        if dry_run:
            typer.echo("dry run: nothing written")
            return
        held = ", ".join(lp.label for lp in plan.labels if lp.in_starter) or "no label"
        typer.echo(f"starter scope {plan.starter_file}: {held}, keys and titles only")
        q = shlex.quote
        typer.echo(
            f"next: edgewise grant issue --agent me --scope {q(str(plan.starter_file))} "
            f"--store {q(str(store))} --brief"
        )
