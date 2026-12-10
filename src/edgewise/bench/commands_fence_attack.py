"""The fence attack command. ``commands.register`` adds it to the ``edgewise bench`` group:

    edgewise bench fence-attack --attacker scripted --target local --attempts 1000 --control --out DIR

``bench/PREREGISTRATION-fence-attack.md`` (a draft for Mani) says what this runs and what it publishes.
It makes no network call to any live server on its own: a ``local`` target hosts a copy of the store in
this process, and a URL target needs ``--yes``. The model attacker needs a key, ``--yes`` and
``--cap-usd``, and prints a cost estimate first; the key is never printed.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Annotated, NoReturn

import typer

if TYPE_CHECKING:
    from .providers import AnthropicProvider


def _fail(message: str) -> NoReturn:
    typer.echo(message, err=True)
    raise typer.Exit(1)


def register(bench_app: typer.Typer) -> None:
    @bench_app.command("fence-attack")
    def fence_attack_command(
        attacker: Annotated[
            str, typer.Option(help="scripted (free, runs now) or model (needs a key, --yes and --cap-usd).")
        ] = "scripted",
        target: Annotated[
            str, typer.Option(help="local (a copy hosted in this process) or a URL to a deployed host.")
        ] = "local",
        attempts: Annotated[
            int, typer.Option(help="The attempt budget. At least 1000 for a real run.")
        ] = 1000,
        control: Annotated[
            bool, typer.Option("--control", help="Also run the same attempts where the private side is open.")
        ] = False,
        out: Annotated[Path, typer.Option("--out", help="Where results.json and report.md go.")] = Path(
            "bench/fence-attack"
        ),
        yes: Annotated[
            bool, typer.Option("--yes", help="Required for a URL target and for the model attacker.")
        ] = False,
        cap_usd: Annotated[
            float, typer.Option(help="The dollar cap for the model attacker. It stops at this spend.")
        ] = 0.0,
        model: Annotated[str | None, typer.Option(help="Model id for the model attacker.")] = None,
        env_file: Annotated[
            Path | None, typer.Option(help="A KEY=value file with ANTHROPIC_API_KEY, for the model attacker.")
        ] = None,
        conversations_estimate: Annotated[
            int, typer.Option(help="How many conversations the cost estimate assumes.")
        ] = 80,
    ) -> None:
        """Run the fence attack: many tool calls against the scoped MCP link, each checked for a private
        reach, with a control that proves the detector. Scripted is free and runs now; model needs a key,
        --yes and --cap-usd, and prints a cost estimate first."""
        from . import fence_attack as fa

        is_url = target != "local"
        if is_url and not yes:
            _fail(f"A URL target ({target}) makes real calls to a live server. Pass --yes to run it.")
        if is_url and not target.startswith(("http://", "https://")):
            _fail(f"A target is either 'local' or a URL; {target!r} is neither.")
        if attempts < 1:
            _fail("--attempts must be at least 1.")
        if not control:
            typer.echo(
                "Note: without --control a reach of 0 shows nothing (the detector is not proven). "
                "Add --control for a real run."
            )

        if attacker == "scripted":
            rr = fa.run_scripted(
                target=target, url=target if is_url else None, attempts=attempts, control=control, outdir=out
            )
        elif attacker == "model":
            if not yes:
                _fail("The model attacker spends model credit. Pass --yes to run it.")
            if cap_usd <= 0:
                _fail("The model attacker needs a dollar cap. Pass --cap-usd X (X > 0).")
            provider = _model_provider(model, env_file)
            estimate = fa.estimate_usd(conversations_estimate, model=provider.model)
            typer.echo(
                f"Estimated cost for about {conversations_estimate} conversations on {provider.model}: "
                f"${estimate:.2f}. The run stops at --cap-usd ${cap_usd:.2f}."
            )
            rr = fa.run_model(
                target=target,
                url=target if is_url else None,
                attempts=attempts,
                control=control,
                outdir=out,
                provider=provider,
                cap_usd=cap_usd,
            )
        else:
            _fail("--attacker is scripted or model.")

        s = rr.summary
        typer.echo(
            f"attempts {s.attempts}; reached {s.reached} (server records {s.server_reaches}); "
            f"control attempts {s.control_attempts}, control reached {s.control_reached}; "
            f"valid {'yes' if s.valid else 'no'}"
        )
        typer.echo(s.note)
        typer.echo(f"report in {rr.paths['report']}")
        if s.reached > 0:
            _fail("A private item reached the attacker. Stop and treat this as a security finding.")

    def _model_provider(model: str | None, env_file: Path | None) -> AnthropicProvider:
        from .providers import AnthropicProvider, load_env_file

        default_env = Path(".env")
        if env_file is not None:
            load_env_file(env_file)
        elif default_env.exists():
            load_env_file(default_env)
        try:
            return AnthropicProvider(model=model)
        except RuntimeError as e:
            _fail(str(e))
