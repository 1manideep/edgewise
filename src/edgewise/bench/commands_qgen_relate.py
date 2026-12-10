"""``edgewise bench questions-relate``: the relate world's generated question sets.

edgewise bench questions-relate --set both --out bench/relate-repo     both files, checked
edgewise bench questions-relate --check-only                           Cypher against the oracle only
edgewise bench questions-relate --set extra-dev --seed S --exclude F --out FILE    an extra dev set
edgewise bench questions-relate --set fresh --seed-from-commit REV --exclude F --out FILE   the fresh test
edgewise bench questions-relate --plan-only --exclude F                counts only, nothing drawn
edgewise bench questions-relate --verify FILE                          a drawn file is what its header says

A new draw (extra dev, fresh test) prints counts only, never a question.

``commands.register`` adds it to the ``edgewise bench`` group.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, NoReturn

import typer

if TYPE_CHECKING:
    from . import qgen_relate_fresh as fr

OLD_SETS = ("dev", "test", "both")
NEW_SETS = ("extra-dev", "fresh")


def _fail(message: str) -> NoReturn:
    typer.echo(message, err=True)
    raise typer.Exit(1)


def _shown(path: Path) -> str:
    """A path as a header records it: relative to the working folder (the repository) when inside it."""
    try:
        return Path(os.path.relpath(path.resolve(), Path.cwd().resolve())).as_posix()
    except ValueError:
        return path.as_posix()


def _excluded(paths: list[Path], ctx: fr.Context) -> list[fr.Excluded]:
    from . import qgen_relate_fresh as fresh

    out = []
    for path in paths:
        if not path.is_file():
            _fail(f"--exclude: no file at {path}")
        try:
            out.append(fresh.read_excluded(path, ctx, shown=_shown(path)))
        except (ValueError, OSError) as e:
            _fail(f"--exclude: {e}")
    for x in out:
        typer.echo(
            f"  excluded {x.path}: {x.questions} questions; items named {len(x.items)} (the extra dev rule), "
            f"named or needed {len(x.needed)} (the fresh test rule)"
        )
    return out


def _options(
    which: str, seed: str | None, commit: str | None, exclude: list[Path], id_prefix: str | None
) -> None:
    """Refuse options that do not fit the set."""
    if which in OLD_SETS:
        if exclude or commit or id_prefix:
            _fail("--exclude, --seed-from-commit and --id-prefix are for --set extra-dev and --set fresh.")
        if seed is not None and not seed.isdigit():
            _fail("the dev and test files take a whole-number --seed (the seed string ends with it).")
    elif which == "extra-dev":
        if commit:
            _fail("--seed-from-commit is for --set fresh.")
        if not seed:
            _fail("--set extra-dev needs --seed (any text; the seed string is the text itself).")
    elif (seed is None) == (commit is None):
        _fail(
            "--set fresh needs --seed-from-commit REV (the rule) or --seed TEXT (a throwaway draw), one only."
        )


def _draw_new(
    which: str,
    out: Path,
    store_path: Path,
    *,
    seed: str | None,
    commit_rev: str | None,
    exclude: list[Path],
    id_prefix: str | None,
) -> None:
    """An extra dev set or the fresh test set, written and checked. Prints counts only."""
    from ..relate_world import build as b
    from ..store import Store
    from . import qgen_relate as q
    from . import qgen_relate_fresh as fresh
    from . import world_relate_repo as wr
    from .runner_v2 import sha256_file

    if out.suffix != ".toml" or out.is_dir():
        _fail("--out takes the .toml file to write for --set extra-dev and --set fresh.")
    if out.exists():
        _fail(f"{out} exists; a draw never overwrites a file (check it with --verify, or remove it first).")
    commit = None
    if commit_rev is not None:
        try:
            commit = fresh.resolve_commit(commit_rev)
        except ValueError as e:
            _fail(f"--seed-from-commit: {e}")
    with Store.open(store_path, read_only=True) as opened:
        ctx = fresh.load(opened)
    typer.echo(f"store {store_path}, graph digest {ctx.digest}")
    typer.echo(f"Cypher and the oracle agree on every eligible anchor of {len(ctx.found)} variants")
    excluded = _excluded(exclude, ctx)
    if which == "fresh":
        d = fresh.fresh_test(
            ctx, excluded, commit=commit, seed=seed, id_prefix=id_prefix or fresh.FRESH_PREFIX
        )
        rule = (
            f"the SHA-256 of commit {commit}" if commit else "given directly: a throwaway draw, not the rule"
        )
        typer.echo(f"seed {d.seed} ({rule})")
    else:
        assert seed is not None
        d = fresh.extra_dev(ctx, excluded, seed=seed, id_prefix=id_prefix or fresh.EXTRA_DEV_PREFIX)
        typer.echo(f"seed {d.seed!r}")
    for line in fresh.summary_lines(d):
        typer.echo(f"  {line}")
    if not d.questions:
        _fail("the draw gave no question; nothing written.")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(fresh.render(d, ctx.digest, at=q.generated_at()), encoding="utf-8")
    manifest = b.MANIFEST_FILE if store_path == b.STORE_FILE and b.MANIFEST_FILE.is_file() else None
    world = wr.load_world(q.ROLE, store=store_path, scopes_dir=b.SCOPES_DIR, manifest=manifest)
    found = wr.check_questions(out, world, texts=wr.store_texts(store_path))
    if found.errors:
        out.unlink()
        ids = sorted({e.split(":", 1)[0] for e in found.errors})
        _fail(
            f"{out}: the world's question check found {len(found.errors)} errors ({', '.join(ids)}); "
            "nothing kept."
        )
    typer.echo(
        f"wrote {out}: {len(d.questions)} questions, SHA-256 {sha256_file(out)}; check: 0 errors, "
        f"{len(found.warnings)} warnings"
    )


def _plan_only(store_path: Path, exclude: list[Path]) -> None:
    from ..store import Store
    from . import qgen_relate_fresh as fresh

    with Store.open(store_path, read_only=True) as opened:
        ctx = fresh.load(opened)
    typer.echo(f"store {store_path}, graph digest {ctx.digest}")
    typer.echo(f"Cypher and the oracle agree on every eligible anchor of {len(ctx.found)} variants")
    excluded = _excluded(exclude, ctx)
    for line in fresh.plan_lines(fresh.plan(ctx, excluded)):
        typer.echo(line)
    typer.echo("counts only: nothing was drawn and nothing written")


def _verify(store_path: Path, path: Path) -> None:
    from ..store import Store
    from . import qgen_relate_fresh as fresh

    if not path.is_file():
        _fail(f"--verify: no file at {path}")
    with Store.open(store_path, read_only=True) as opened:
        ctx = fresh.load(opened)
    try:
        problems = fresh.verify(path, ctx)
    except (ValueError, OSError) as e:
        problems = [f"{path}: {e}"]
    if problems:
        _fail("\n".join(problems))
    h = fresh.read_header(path.read_text(encoding="utf-8"))
    rule = f", seed the SHA-256 of commit {h.commit}" if h.commit else ""
    typer.echo(
        f"verified {path}: the {h.draw} draw its header describes gives these bytes "
        f"({len(h.excluded)} excluded files as recorded{rule})"
    )


def register(bench_app: typer.Typer) -> None:
    @bench_app.command("questions-relate")
    def questions_relate_command(
        which: Annotated[
            str, typer.Option("--set", help="dev, test or both (the first files); extra-dev or fresh.")
        ] = "both",
        out: Annotated[
            Path | None,
            typer.Option(
                help="The file to write (one set) or the folder (both sets, or one set by its usual name). "
                "An extra dev or fresh draw takes a .toml file and never overwrites one."
            ),
        ] = None,
        store: Annotated[
            Path | None, typer.Option(help="The relate world's store (default data/relate-repo.rl).")
        ] = None,
        seed: Annotated[
            str | None,
            typer.Option(
                help="The draw's seed. For dev and test a whole number the set's seed string ends with "
                "(default 1); for extra-dev and fresh any text, used as the seed string itself."
            ),
        ] = None,
        seed_from_commit: Annotated[
            str | None,
            typer.Option(
                "--seed-from-commit",
                help="For --set fresh: the seed is the SHA-256 of this commit's 40-character id (the rule).",
            ),
        ] = None,
        exclude: Annotated[
            list[Path] | None,
            typer.Option(
                help="A question file whose anchors the draw leaves out (repeat for more). For extra-dev, "
                "fresh and --plan-only."
            ),
        ] = None,
        id_prefix: Annotated[
            str | None,
            typer.Option(
                help="Question ids are PREFIX-NN (default gen-xdev for extra-dev, gen-fresh for fresh)."
            ),
        ] = None,
        plan_only: Annotated[
            bool,
            typer.Option(
                "--plan-only",
                help="Counts only: the eligible anchors left per variant and cell after --exclude, and the "
                "mix a fresh draw would get. Draws nothing and writes nothing.",
            ),
        ] = False,
        verify: Annotated[
            Path | None,
            typer.Option(
                help="Check that an extra dev or fresh file is exactly the draw its header describes."
            ),
        ] = None,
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
        item dev names or needs. Extra dev and fresh test draws leave out every anchor of the --exclude
        files. Set SOURCE_DATE_EPOCH to rebuild a file byte for byte."""
        from ..relate_world import build as b
        from ..store import Store
        from . import qgen_relate as q
        from . import world_relate_repo as wr

        if which not in (*OLD_SETS, *NEW_SETS):
            _fail("--set takes dev, test, both, extra-dev or fresh.")
        store_path = store or b.STORE_FILE
        if not store_path.is_file():
            _fail(f"no store at {store_path}; build it with `edgewise relate-world build`.")
        exclude = exclude or []
        try:
            if verify is not None:
                _verify(store_path, verify)
                return
            if plan_only:
                _plan_only(store_path, exclude)
                return
            if not check_only and out is None:
                _fail("--out is required unless --check-only, --plan-only or --verify.")
            if not check_only:
                _options(which, seed, seed_from_commit, exclude, id_prefix)
            if which in NEW_SETS and not check_only:
                assert out is not None
                _draw_new(
                    which,
                    out,
                    store_path,
                    seed=seed,
                    commit_rev=seed_from_commit,
                    exclude=exclude,
                    id_prefix=id_prefix,
                )
                return
            with Store.open(store_path, read_only=True) as opened:
                if check_only:
                    digest, anchors = q.check_only(opened)
                else:
                    made = q.generate(opened, seed=int(seed or q.DEFAULT_SEED))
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
