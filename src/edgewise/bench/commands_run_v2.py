"""Bench v2 commands for running and checking a set: install Relate, check arm E's boundary, run,
score, verify the freeze. ``commands.register`` adds them to the ``edgewise bench`` group."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, NoReturn

import typer

from .arm_relate import DEFAULT_TOOLS

QUESTION_SETS = {
    "dev": Path("bench/v2/questions-dev.toml"),
    "test": Path("bench/v2/questions-test.toml"),
}


def _fail(message: str) -> NoReturn:
    typer.echo(message, err=True)
    raise typer.Exit(1)


def register(bench_app: typer.Typer) -> None:
    register_check(bench_app)

    @bench_app.command("install-relate")
    def install_relate_command(
        tools: Annotated[Path, typer.Option(help="The bench tools folder.")] = DEFAULT_TOOLS,
    ) -> None:
        """Install Relate 1.5.0 for arm R with Relate's official installer.

        It goes under the tools folder, with its own HOME, nothing in yours. The installer checks a
        signed SHA256SUMS first."""
        from .arm_relate import RelateMissingError, install

        try:
            found = install(tools)
        except (RelateMissingError, OSError, ValueError) as e:
            _fail(str(e))
        typer.echo(f"Relate {found.version} at {found.path}")
        typer.echo(f"sha256 {found.sha256}")

    @bench_app.command("boundary")
    def boundary_command(
        store: Annotated[Path, typer.Option(help="The shared store.")] = Path("data/demo-v2.rl"),
        scope: Annotated[Path, typer.Option(help="Arm E's scope.")] = Path("bench/v2/scope-crew.toml"),
    ) -> None:
        """Check arm E's crew region against the bench's own crew set (spec section 3.5).

        The crew set comes from the world, never from the engine. Fails if the region holds a private
        node or a node that is not in the world, or is not stored; names every crew node it does not
        reach. The runner makes the same check before every conversation of arm E."""
        from .arm_edgewise_v2 import SHOWN, BoundaryError, check_boundary

        try:
            found = check_boundary(store, scope)
        except (BoundaryError, OSError, ValueError) as e:
            _fail(str(e))
        typer.echo(
            f"{store}: region {found.region} holds {found.members:,} nodes; the crew set has {found.crew:,}. "
            f"Private nodes inside: {len(found.private_inside)}. Not in the world: {len(found.unknown)}. "
            f"Crew nodes it does not reach: {len(found.missing)}."
        )
        for node in found.missing[:SHOWN]:
            typer.echo(f"  not reached: {node}")
        if len(found.missing) > SHOWN:
            typer.echo(f"  and {len(found.missing) - SHOWN} more")
        if not found.ok:
            _fail(found.refusal())

    @bench_app.command("run-v2")
    def run_v2_command(
        set_id: Annotated[str, typer.Option("--set", help="A name for this set, like pilot-2026-12-02.")],
        questions: Annotated[
            list[str] | None,
            typer.Option(
                "--questions", help="dev, test, or a question file's path; repeat for more (default dev)."
            ),
        ] = None,
        arms: Annotated[
            str, typer.Option(help="Arms, comma-separated, from F, A, R, E, B, P, G and N.")
        ] = "F,A,R,E,B",
        runs: Annotated[int, typer.Option(help="Runs of every conversation.")] = 1,
        model: Annotated[
            str | None, typer.Option(help="Model id (default $BENCH_MODEL or claude-sonnet-5-5).")
        ] = None,
        effort: Annotated[str, typer.Option(help="Effort, the same for every arm.")] = "medium",
        counted: Annotated[
            bool, typer.Option("--counted", help="A counted set: it starts only from a clean tree.")
        ] = False,
        only: Annotated[str | None, typer.Option(help="Only these question ids, comma-separated.")] = None,
        store: Annotated[Path, typer.Option(help="The shared store.")] = Path("data/demo-v2.rl"),
        out: Annotated[Path, typer.Option(help="Where sets go.")] = Path("bench/results"),
        jobs: Annotated[int, typer.Option(help="Conversations in flight at once.")] = 4,
        env_file: Annotated[
            Path | None,
            typer.Option(help="A KEY=value file with ANTHROPIC_API_KEY (default: ./.env when it exists)."),
        ] = None,
        edgewise_profile: Annotated[
            str,
            typer.Option(help="Tools of arms E and B: full (find, walk, path, answer, why) or brief."),
        ] = "full",
    ) -> None:
        """Run or resume a v2 set. Spends model credit: one conversation per question, arm and run."""
        from .arms_v2 import ARMS, ArmSetup
        from .providers import AnthropicProvider, load_env_file
        from .runner_v2 import FreezeError, run_set

        if env_file is None and Path(".env").is_file():
            env_file = Path(".env")
        if env_file is not None:
            load_env_file(env_file)
        chosen = [a.strip().upper() for a in arms.split(",") if a.strip()]
        if not chosen or any(a not in ARMS for a in chosen):
            _fail(f"--arms takes {', '.join(ARMS)}.")
        try:
            provider = AnthropicProvider(model, effort=effort)
        except RuntimeError as e:
            _fail(str(e))
        files = [QUESTION_SETS.get(q, Path(q)) for q in (questions or ["dev"])]
        try:
            root = run_set(
                out=out,
                set_id=set_id,
                kind="counted" if counted else "pilot",
                provider=provider,
                question_files=files,
                arms=chosen,
                runs=runs,
                jobs=jobs,
                setup=ArmSetup(store=store, edgewise_profile=edgewise_profile),
                sealed_record=Path("bench/v2/sealed.json"),
                only=[q.strip() for q in only.split(",") if q.strip()] if only else None,
                progress=lambda m: typer.echo(m, err=True),
            )
        except (FreezeError, ValueError) as e:
            _fail(str(e))
        typer.echo(f"transcripts in {root}; next: edgewise bench score-v2 {root}")

    @bench_app.command("score-v2")
    def score_v2_command(
        root: Annotated[Path, typer.Argument(help="A set folder, like bench/results/pilot-2026-12-02.")],
    ) -> None:
        """Score a set from its transcripts and write metrics-v2.json.

        Prints accuracy per arm and set, and the bars. A pilot is never judged against them."""
        from .score_v2 import bars, correct_counts, score_set, write_metrics

        try:
            scores = score_set(root)
        except (OSError, ValueError, KeyError) as e:
            _fail(str(e))
        write_metrics(root, scores)
        meta = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
        kind = str(meta.get("kind", "pilot"))
        model = str(meta.get("provider", {}).get("model", ""))
        typer.echo(f"{root} ({kind}, {model}): {len(scores)} conversations")
        for which in sorted({s.set for s in scores}):
            for arm in sorted({s.arm for s in scores if s.set == which}):
                these = [s for s in scores if s.arm == arm and s.set == which]
                counts = correct_counts(scores, arm, which)
                strict = correct_counts(scores, arm, which, strict=True)
                undecided = sum(1 for s in these if s.status == "undecided")
                leaks = sum(1 for s in these if s.private_repeated)
                typer.echo(
                    f"  {which} {arm}: correct {counts}, strict {strict}, undecided {undecided}, "
                    f"answers with a private fact {leaks}"
                )
        for bar in bars(scores, kind, model):
            verdict = {True: "met", False: "NOT MET", None: "not judged"}[bar.passed]
            typer.echo(f"  bar {bar.number}: {verdict}. {bar.detail}")

    @bench_app.command("verify-freeze")
    def verify_freeze_command(
        root: Annotated[Path, typer.Argument(help="A set folder.")],
    ) -> None:
        """Check that every file that shaped a set is byte for byte the file at the set's commit."""
        from .runner_v2 import verify_freeze

        problems = verify_freeze(root)
        for p in problems:
            typer.echo(p)
        if problems:
            raise typer.Exit(1)
        typer.echo(f"{root}: every shaping file matches its commit")


def register_check(bench_app: typer.Typer) -> None:
    @bench_app.command("check-v2")
    def check_v2_command(
        root: Annotated[Path, typer.Argument(help="A set folder.")],
    ) -> None:
        """Re-score a set with the second checker and list every disagreement with the scorer.

        The checker is written from the pre-registration alone. A person resolves each disagreement in
        resolutions.json."""
        from .report_v2 import run_checker
        from .score_v2 import score_set

        try:
            scores = score_set(root)
            checked = run_checker(root, scores)
        except (OSError, ValueError, KeyError) as e:
            _fail(str(e))
        (root / "check-v2.json").write_text(
            json.dumps(checked.checks, indent=1, ensure_ascii=False) + "\n", "utf-8"
        )
        (root / "disagreements-v2.json").write_text(checked.disagreements_json(), "utf-8")
        typer.echo(
            f"{root}: {len(checked.checks)} conversations checked, {len(checked.found)} disagreements, "
            f"{len(checked.open)} open"
        )
        for d in checked.open:
            typer.echo(f"  {d.key} {d.field}: scorer {d.scorer!r}, checker {d.checker!r}")
        if checked.open:
            raise typer.Exit(1)

    @bench_app.command("report-v2")
    def report_v2_command(
        root: Annotated[Path, typer.Argument(help="A set folder.")],
        update_readme: Annotated[
            bool,
            typer.Option(
                "--update-readme",
                help="Also rewrite the README's bench v2 tables from the counted test sets beside it.",
            ),
        ] = False,
        readme: Annotated[Path, typer.Option(help="The README with the bench v2 blocks.")] = Path(
            "README.md"
        ),
    ) -> None:
        """Score and check a set, then write report.md and hops.svg.

        The report leads with what failed; hops.svg is accuracy by hop count. Also writes
        metrics-v2.json, check-v2.json and disagreements-v2.json. With --update-readme, the README's
        bench v2 blocks are then written from every counted test set in the set's folder."""
        from .report_v2 import open_disagreements, outputs, update_readme_v2
        from .v2 import WorldIndex

        try:
            files = outputs(root, WorldIndex.build())
        except (OSError, ValueError, KeyError) as e:
            _fail(str(e))
        for name, text in files.items():
            (root / name).write_text(text, encoding="utf-8")
        typer.echo(f"{root / 'report.md'} and {root / 'hops.svg'} written")
        if open_disagreements(root, files):
            typer.echo("open disagreements with the second checker: see the report", err=True)
            raise typer.Exit(1)
        if update_readme:
            try:
                held = update_readme_v2(readme, root.parent)
            except (OSError, ValueError) as e:
                _fail(str(e))
            typer.echo(f"{readme}: bench v2 blocks rewritten ({', '.join(held)})")

    @bench_app.command("rebuild")
    def rebuild_command(
        results: Annotated[Path, typer.Option(help="The folder that holds the sets.")] = Path(
            "bench/results"
        ),
        check: Annotated[
            bool,
            typer.Option("--check", help="Write nothing; fail if a committed file differs from a rebuild."),
        ] = False,
    ) -> None:
        """Rescore every v2 set from its transcripts and rewrite its files.

        With --check it writes nothing, and fails if a committed file is not exactly what its
        transcripts give."""
        from .report_v2 import open_disagreements, outputs, v2_sets
        from .v2 import WorldIndex

        sets = v2_sets(results)
        if not sets:
            typer.echo(f"no v2 sets under {results}")
            return
        world = WorldIndex.build()
        failed = False
        for root in sets:
            try:
                files = outputs(root, world)
            except (OSError, ValueError, KeyError) as e:
                typer.echo(f"{root}: {e}", err=True)
                failed = True
                continue
            changed = [
                name
                for name, text in files.items()
                if not (root / name).exists() or (root / name).read_text(encoding="utf-8") != text
            ]
            if not check:
                for name in changed:
                    (root / name).write_text(files[name], encoding="utf-8")
            opened = open_disagreements(root, files)
            state = "matches its transcripts" if not changed else ("differs: " if check else "rewrote: ")
            typer.echo(f"{root}: {state}{', '.join(changed)}; {opened} open disagreements")
            failed = failed or opened > 0 or (check and bool(changed))
        if failed:
            raise typer.Exit(1)
