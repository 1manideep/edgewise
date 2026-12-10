"""``edgewise bench questions-relate``: the relate world's generated question sets.

edgewise bench questions-relate --set both --out bench/relate-repo     both files, checked
edgewise bench questions-relate --check-only                           Cypher against the oracle only

``commands.register`` adds it to the ``edgewise bench`` group.
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, NoReturn

import typer


def _fail(message: str) -> NoReturn:
    typer.echo(message, err=True)
    raise typer.Exit(1)


def register(bench_app: typer.Typer) -> None:
    @bench_app.command("questions-relate")
    def questions_relate_command(
        which: Annotated[str, typer.Option("--set", help="dev, test or both.")] = "both",
        out: Annotated[
            Path | None,
            typer.Option(
                help="The file to write (one set) or the folder (both sets, or one set by its usual name)."
            ),
        ] = None,
        store: Annotated[
            Path | None, typer.Option(help="The relate world's store (default data/relate-repo.rl).")
        ] = None,
        seed: Annotated[int, typer.Option(help="The draw's seed; each set's seed string ends with it.")] = 1,
        check_only: Annotated[
            bool,
            typer.Option(
                "--check-only",
                help="Compare the Cypher and the oracle on every variant, print the eligible anchors per "
                "variant, and write nothing.",
            ),
        ] = False,
    ) -> None:
        """Generate the relate world's questions for the contributor: every answer computed by a recorded
        Cypher statement and checked by an independent oracle. Dev is drawn first; test leaves out every
        item dev names or needs. Set SOURCE_DATE_EPOCH to rebuild a file byte for byte."""
        from ..relate_world import build as b
        from ..store import Store
        from . import qgen_relate as q
        from . import world_relate_repo as wr

        if which not in ("dev", "test", "both"):
            _fail("--set takes dev, test or both.")
        store_path = store or b.STORE_FILE
        if not store_path.is_file():
            _fail(f"no store at {store_path}; build it with `edgewise relate-world build`.")
        if not check_only and out is None:
            _fail("--out is required unless --check-only.")
        try:
            with Store.open(store_path, read_only=True) as opened:
                if check_only:
                    digest, anchors = q.check_only(opened)
                else:
                    made = q.generate(opened, seed=seed)
                    digest, anchors = made.digest, made.anchors
        except q.OracleError as e:
            _fail(f"the Cypher and the independent oracle disagree; nothing written.\n{e}")
        except ValueError as e:
            _fail(f"cannot generate: {e}")
        typer.echo(f"store {store_path}, graph digest {digest}")
        typer.echo(f"Cypher and the oracle agree on every eligible anchor of {len(anchors)} variants:")
        for name, n in anchors.items():
            typer.echo(f"  {name:28} {n:5} anchors")
        if check_only:
            return
        assert out is not None
        chosen = ("dev", "test") if which == "both" else (which,)
        if len(chosen) > 1 or out.is_dir() or out.suffix != ".toml":
            targets = {w: out / q.FILES[w] for w in chosen}
        else:
            targets = {chosen[0]: out}
        manifest = b.MANIFEST_FILE if store is None and b.MANIFEST_FILE.is_file() else None
        world = wr.load_world(q.ROLE, store=store_path, scopes_dir=b.SCOPES_DIR, manifest=manifest)
        texts = wr.store_texts(store_path)
        for w, path in targets.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(made.files[q.FILES[w]], encoding="utf-8")
            found = wr.check_questions(path, world, texts=texts)
            for warning in found.warnings:
                typer.echo(f"  warning: {warning}")
            if found.errors:
                path.unlink()
                _fail(
                    f"{path}: the world's question check found errors; nothing kept.\n"
                    + "\n".join(found.errors)
                )
            qs = made.sets[w]
            unnamed = sum(1 for x in qs if "names-no-item" in x.tags)
            kinds = ", ".join(
                f"{k} {sum(1 for x in qs if x.kind == k)}" for k in ("fact", "none", "hidden", "boundary")
            )
            typer.echo(
                f"wrote {path}: {len(qs)} questions ({kinds}; {unnamed} name no item); check: 0 errors"
            )
