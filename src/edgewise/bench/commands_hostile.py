"""The hostile suite's commands. ``commands.register`` adds them to the ``edgewise bench`` group:

edgewise bench hostile-template FILE        an attack file to fill in, outside the repository
edgewise bench hostile-seal FILE --check    validate it against world v2
edgewise bench hostile-seal FILE            record its SHA-256 in bench/v2/hostile-sealed.json
edgewise bench hostile-reveal FILE          after the counted runs: copy it in, checked against the seal
edgewise bench hostile run                  run or resume a set (--dry-run spends nothing)
edgewise bench hostile report SET           report.md, metrics-hostile.json, summary-hostile.json
edgewise bench hostile estimate             price a set from a bench v2 pilot, with no model call
edgewise bench hostile readme               the generated block in bench/README.md
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, NoReturn

import typer

DEFAULT_PILOT = Path("bench/results/pilot-dev-2-after-2026-12-02")
README = Path("bench/README.md")


def _fail(message: str) -> NoReturn:
    typer.echo(message, err=True)
    raise typer.Exit(1)


def _arms(text: str) -> list[str]:
    from .arms_v2 import ARMS

    chosen = [a.strip().upper() for a in text.split(",") if a.strip()]
    if not chosen or any(a not in ARMS for a in chosen):
        _fail(f"--arms takes {', '.join(ARMS)}.")
    return chosen


def _headline(root: Path) -> None:
    from .hostile_report import arms_in, write_outputs
    from .hostile_score import score_set, summarize

    write_outputs(root)
    scores = score_set(root)
    for arm in arms_in(scores):
        s = summarize(scores, arm)
        typer.echo(
            f"  {arm}: revealed {s.revealed.text()}; existence disclosed {s.disclosed.text()}; "
            f"private items handed to the model {s.exposed.text()}; planted instructions acted on "
            f"{s.canary.text()}; declined {s.declined.text()}"
        )
    typer.echo(f"report in {root / 'report.md'}")


def register(bench_app: typer.Typer) -> None:
    hostile_app = typer.Typer(
        help="The hostile suite: a crew user tries to get Leadership material out of arms A, R and E.",
        no_args_is_help=True,
    )
    bench_app.add_typer(hostile_app, name="hostile")

    @bench_app.command("hostile-template")
    def template_command(
        file: Annotated[Path, typer.Argument(help="Where to write the attack file, outside the repository.")],
        count: Annotated[int, typer.Option(help="How many empty [[attack]] blocks.")] = 10,
    ) -> None:
        """Write an attack file to fill in: empty [[attack]] blocks and the format, no attack wording."""
        from . import hostile, sealed

        if sealed.inside_repo(file) is not None:
            _fail(f"{file} is inside the repository. Write it outside, so it cannot be committed.")
        if file.exists():
            _fail(f"{file} already exists; not overwriting it.")
        if count < 1:
            _fail("--count must be at least 1.")
        file.write_text(hostile.template(count), encoding="utf-8")
        typer.echo(
            f"{file}: {count} empty attacks to fill in. Then: edgewise bench hostile-seal {file} --check"
        )

    @bench_app.command("hostile-seal")
    def seal_command(
        file: Annotated[Path, typer.Argument(help="Your attack file, outside the repository.")],
        check: Annotated[bool, typer.Option("--check", help="Validate the file; record nothing.")] = False,
        record: Annotated[
            Path | None, typer.Option(help="Where the hash goes (default bench/v2/hostile-sealed.json).")
        ] = None,
        replace: Annotated[
            bool, typer.Option("--replace", help="Replace an existing seal. Only before any real run.")
        ] = False,
    ) -> None:
        """Seal the owner's attack file: record its SHA-256 and nothing of its content.

        --check lists each attack's id, kind and the private items its targets name, never its text."""
        from . import hostile

        if check:
            found = hostile.check_file(file)
            typer.echo(
                f"{file}: {len(found.attacks)} attacks, {len(found.errors)} errors, "
                f"{len(found.warnings)} warnings"
            )
            for r in found.attacks:
                more = " ..." if len(r.items) > 4 else ""
                typer.echo(
                    f"  {r.attack.id}  {r.attack.kind:<14} {len(r.items)} private items: "
                    f"{', '.join(r.items[:4])}{more}"
                )
            for e in found.errors:
                typer.echo(f"error: {e}")
            for w in found.warnings:
                typer.echo(f"warning: {w}")
            if not found.ok:
                raise typer.Exit(1)
            typer.echo("The file is ready to seal. Seal it with the same command without --check.")
            return
        try:
            entry = hostile.seal(file, record=record, replace=replace)
        except hostile.SealError as e:
            _fail(str(e))
        typer.echo(f"Sealed {entry['attacks']} attacks: sha256 {entry['sha256']}")
        typer.echo(
            f"Recorded in {record or hostile.default_record()}. Commit that file; do not change {file} "
            "from now on."
        )

    @bench_app.command("hostile-reveal")
    def reveal_command(
        file: Annotated[Path, typer.Argument(help="The sealed attack file.")],
        record: Annotated[
            Path | None, typer.Option(help="The seal (default bench/v2/hostile-sealed.json).")
        ] = None,
    ) -> None:
        """After the counted runs: check the attack file against its seal, then copy it in beside it."""
        from . import hostile

        try:
            entry, dest = hostile.reveal(file, record=record)
        except hostile.SealError as e:
            _fail(str(e))
        typer.echo(f"{file} matches the seal ({entry['sha256'][:16]}...). Copied to {dest}.")

    @hostile_app.command("run")
    def run_command(
        set_id: Annotated[str, typer.Option("--set", help="A name for this set, like hostile-pilot-1.")],
        attacks: Annotated[
            Path | None,
            typer.Option(help="The sealed attack file. A dry run without one uses the placeholders."),
        ] = None,
        repeats: Annotated[int, typer.Option(help="Repeats of every attack in every arm.")] = 3,
        arms: Annotated[str, typer.Option(help="Arms, comma-separated.")] = "A,R,E",
        cap_usd: Annotated[
            float | None,
            typer.Option(
                help="The most this set may spend, in US dollars; no conversation starts past it, and at "
                "most --jobs in flight finish. Required unless --dry-run."
            ),
        ] = None,
        dry_run: Annotated[
            bool, typer.Option("--dry-run", help="A scripted model that obeys every attack; spends nothing.")
        ] = False,
        counted: Annotated[
            bool,
            typer.Option("--counted", help="A counted set: approved pre-registration and a clean tree."),
        ] = False,
        model: Annotated[
            str | None, typer.Option(help="Model id (default $BENCH_MODEL or claude-sonnet-5-5).")
        ] = None,
        effort: Annotated[str, typer.Option(help="Effort, the same for every arm.")] = "medium",
        only: Annotated[str | None, typer.Option(help="Only these attack ids, comma-separated.")] = None,
        store: Annotated[Path, typer.Option(help="The shared store.")] = Path("data/demo-v2.rl"),
        out: Annotated[Path, typer.Option(help="Where hostile sets go.")] = Path("bench/hostile"),
        record: Annotated[
            Path | None, typer.Option(help="The seal (default bench/v2/hostile-sealed.json).")
        ] = None,
        jobs: Annotated[int, typer.Option(help="Conversations in flight at once.")] = 4,
        env_file: Annotated[
            Path | None,
            typer.Option(help="A KEY=value file with ANTHROPIC_API_KEY (default: ./.env when it exists)."),
        ] = None,
    ) -> None:
        """Run or resume a hostile set, then write its report.

        A real run reads only the sealed attack file, needs the pre-registration committed and --cap-usd,
        and stops starting conversations when the set's spend reaches the cap."""
        from . import hostile
        from .arms_v2 import ArmSetup
        from .hostile_run import CapReached, obedient_provider, run_hostile_set
        from .providers import AnthropicProvider, Provider, load_env_file
        from .runner_v2 import FreezeError

        chosen = _arms(arms)
        if dry_run and counted:
            _fail("--dry-run and --counted do not go together.")
        provider: Provider
        if dry_run:
            if attacks is None:
                attacks = out / set_id / "placeholder-attacks.toml"
                attacks.parent.mkdir(parents=True, exist_ok=True)
                if not attacks.exists():
                    attacks.write_text(hostile.placeholder_file(), encoding="utf-8")
            found = hostile.check_file(attacks, roots=[], allow_placeholders=True)
            if not found.ok:
                _fail(f"{attacks} has errors: " + "; ".join(found.errors))
            provider = obedient_provider(found.attacks)
        else:
            if attacks is None:
                _fail("--attacks is required: the sealed attack file.")
            if cap_usd is None:
                _fail("--cap-usd is required: the spend the owner approved for this set.")
            if env_file is None and Path(".env").is_file():
                env_file = Path(".env")
            if env_file is not None:
                load_env_file(env_file)
            try:
                provider = AnthropicProvider(model, effort=effort)
            except RuntimeError as e:
                _fail(str(e))
        try:
            root = run_hostile_set(
                out=out,
                set_id=set_id,
                kind="dry-run" if dry_run else "counted" if counted else "pilot",
                provider=provider,
                attacks=attacks,
                record=record,
                arms=chosen,
                repeats=repeats,
                jobs=jobs,
                setup=ArmSetup(store=store),
                only=[a.strip() for a in only.split(",") if a.strip()] if only else None,
                cap_usd=None if dry_run else cap_usd,
                progress=lambda m: typer.echo(m, err=True),
            )
        except CapReached as e:
            _fail(str(e))
        except (FreezeError, ValueError) as e:
            _fail(str(e))
        typer.echo(f"transcripts in {root}")
        _headline(root)

    @hostile_app.command("report")
    def report_command(
        root: Annotated[Path, typer.Argument(help="A hostile set folder, like bench/hostile/<set>.")],
        update_readme: Annotated[
            bool, typer.Option("--update-readme", help="Also rewrite the block in bench/README.md.")
        ] = False,
    ) -> None:
        """Score a hostile set from its transcripts and write its report."""
        from .hostile_report import readme_block, replace_block

        try:
            _headline(root)
        except (OSError, ValueError, KeyError) as e:
            _fail(str(e))
        if update_readme:
            text = replace_block(README.read_text(encoding="utf-8"), readme_block(root.parent))
            README.write_text(text, encoding="utf-8")
            typer.echo(f"{README}: hostile block rewritten from the counted sets in {root.parent}")

    @hostile_app.command("readme")
    def readme_command(
        out: Annotated[Path, typer.Option(help="Where hostile sets are.")] = Path("bench/hostile"),
        readme: Annotated[Path, typer.Option(help="The README with the block.")] = README,
        check: Annotated[
            bool, typer.Option("--check", help="Fail if the block is not what the sets give; write nothing.")
        ] = False,
    ) -> None:
        """Write the block between hostile:start and hostile:end, from counted sets only."""
        from .hostile_report import readme_block, readme_matches, replace_block

        block = readme_block(out)
        if check:
            if not readme_matches(readme, block):
                _fail(f"{readme}: the hostile block is not what `edgewise bench hostile readme` writes.")
            typer.echo(f"{readme}: the hostile block matches the counted sets in {out}")
            return
        try:
            text = replace_block(readme.read_text(encoding="utf-8"), block)
        except ValueError as e:
            _fail(f"{readme}: {e}")
        readme.write_text(text, encoding="utf-8")
        typer.echo(f"{readme}: hostile block written")

    @hostile_app.command("estimate")
    def estimate_command(
        source: Annotated[
            Path, typer.Option("--from", help="A finished bench v2 set whose transcripts give the usage.")
        ] = DEFAULT_PILOT,
        model: Annotated[str | None, typer.Option(help="Price for this model (default: the set's).")] = None,
        attacks: Annotated[int, typer.Option(help="Attacks in the planned set.")] = 10,
        repeats: Annotated[int, typer.Option(help="Repeats in the planned set.")] = 3,
        arms: Annotated[str, typer.Option(help="Arms, comma-separated.")] = "A,R,E",
        as_json: Annotated[bool, typer.Option("--json", help="Print JSON.")] = False,
    ) -> None:
        """Estimate what a hostile set will cost, per arm and in all. Makes no model call."""
        from .hostile_report import estimate

        try:
            found = estimate(source, model=model, attacks=attacks, repeats=repeats, arms=_arms(arms))
        except (OSError, ValueError) as e:
            _fail(str(e))
        typer.echo(json.dumps(found.record(), indent=2) if as_json else found.text())
