"""``edgewise world linear TEAM``: a Linear team as a store with a grant whose fence keeps out every team
that is not public.

    read      every team the key sees, the team's issues (newest change first) and its projects; each
              response saved under raw/ (or, with --from DIR, read from the responses saved there)
    build     the store, the member scope with its region, the check that no fenced item is in it, the
              manifest
    grant     the member grant, with brief, and the line that serves it to Claude Code

The API key comes from LINEAR_API_KEY and goes only into the request header.
"""

from __future__ import annotations

import json
import shlex
import shutil
import time
from pathlib import Path
from typing import Annotated, NoReturn

import typer


def _fail(message: str) -> NoReturn:
    typer.echo(message, err=True)
    raise typer.Exit(1)


def _n(count: int, one: str, many: str | None = None) -> str:
    return f"{count:,} {one if count == 1 else many or one + 's'}"


def register(world_app: typer.Typer) -> None:
    @world_app.command("linear")
    def linear_command(
        team: Annotated[str, typer.Argument(help="The team's key, like ENG.")],
        from_: Annotated[
            Path | None,
            typer.Option("--from", help="Build from the responses saved in this folder; no network, no key."),
        ] = None,
        dir: Annotated[
            Path | None, typer.Option("--dir", help="The world folder (default worlds/linear/TEAM).")
        ] = None,
        max_issues: Annotated[
            int, typer.Option(min=1, help="Read at most this many issues, newest change first.")
        ] = 2000,
        max_calls: Annotated[int, typer.Option(min=1, help="Stop after this many API calls.")] = 200,
        reserve: Annotated[
            int, typer.Option(min=0, help="Never spend the key's last requests of the hour.")
        ] = 50,
        no_grants: Annotated[
            bool, typer.Option("--no-grants", help="Build the store; issue no grant.")
        ] = False,
        home: Annotated[
            Path | None, typer.Option("--home", help="State folder (default $EDGEWISE_HOME or ./.edgewise).")
        ] = None,
        ttl: Annotated[str, typer.Option(help="The grant's time to live, like 8h.")] = "8h",
    ) -> None:
        """Turn a Linear team into a store with a member grant; teams that are not public are fenced."""
        from ..cli import parse_ttl
        from ..grants import GrantError, GrantRequest, Home, grants_for_store
        from ..region import RegionError
        from ..relate_world.build import BuildError
        from ..scope import ScopeError
        from ..store import StoreError
        from . import build as b
        from . import fetch as f

        try:
            key = b.check_team(team)
            ttl_seconds = parse_ttl(ttl)
        except (f.FetchError, typer.BadParameter) as e:
            _fail(str(e))
        wd = b.WorldDir(dir) if dir is not None else b.WorldDir.for_team(key)
        t0 = time.perf_counter()
        if from_ is not None:
            try:
                transport = f.recorded(from_)
            except f.FetchError as e:
                _fail(str(e))
            fetcher = f.Fetcher(transport, None, max_calls=max_calls, reserve=reserve)
            source = f"saved responses in {from_}"
        else:
            secret = f.key_from_env()
            if secret is None:
                _fail(
                    f"set {f.KEY_ENV} to a personal API key (Linear: Settings, Security and access, Personal "
                    "API keys), or build from saved responses with --from DIR"
                )
            _clear_raw(wd.raw)
            fetcher = f.Fetcher(f.live(secret), wd.raw, max_calls=max_calls, reserve=reserve)
            source = "api.linear.app (the key in LINEAR_API_KEY)"
        typer.echo(f"linear: team {key} into {wd.root}, from {source}")
        try:
            got = b.read(fetcher, key, max_issues=max_issues)
        except f.FetchError as e:
            _fail(str(e))
        t_read = time.perf_counter() - t0
        cut = "; cut: " + ", ".join(f"{n} {what}" for what, n in got.cuts.items()) if got.cuts else ""
        typer.echo(
            f"read: {_n(got.calls, 'call')}, {_n(len(got.teams), 'team')} seen, "
            f"{_n(len(got.issues), 'issue')}, {_n(len(got.projects), 'project')} ({t_read:.1f} s){cut}"
        )
        if fetcher.saved:
            typer.echo(f"saved: {_n(len(fetcher.saved), 'response')} in {wd.raw} (no header, no key)")
        try:
            built = b.build(got, wd, log=lambda line: typer.echo(f"  {line}"))
        except (BuildError, ScopeError, RegionError, StoreError, ValueError) as e:
            _fail(str(e))
        c = built.counts
        nodes = ", ".join(f"{n:,} {label}" for label, n in c["nodes"].items())
        typer.echo(f"store: {built.store}, {c['total_nodes']:,} nodes ({nodes})")
        fenced = ", ".join(built.fenced) or "none"
        typer.echo(
            f"fence: teams that are not public: {fenced}; region {built.region_id} holds "
            f"{built.members:,} items and none of the {built.kept_out:,} fenced ones"
        )
        seconds = {**built.seconds, "read": t_read}
        body = b.manifest(
            got, built, source="saved responses" if from_ else "api.linear.app", seconds=seconds
        )
        wd.manifest.write_text(json.dumps(body, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        typer.echo(f"manifest: {wd.manifest}")
        if not no_grants:
            h = Home(home)
            agent = b.scope_id(key)
            try:
                (g,) = grants_for_store(
                    h, wd.store, [GrantRequest(agent, wd.scope_file, ttl_seconds, brief=True)]
                )
            except (GrantError, ScopeError, StoreError, RegionError, OSError) as e:
                _fail(str(e))
            path = h.grant_path(g.agent, g.scope_id, g.store_id)
            typer.echo(f"grant {b.ROLE}: {path}")
            exe = shutil.which("edgewise") or "edgewise"
            line = [
                "claude", "mcp", "add", f"edgewise-{agent}", "--", exe, "serve",
                "--home", str(h.root.resolve()), "--store", str(wd.store.resolve()),
                "--grant", str(path.resolve()),
            ]  # fmt: skip
            typer.echo(f"  {shlex.join(line)}")
        typer.echo(f"total {time.perf_counter() - t0:.1f} s")


def _clear_raw(raw: Path) -> None:
    """A live read starts from an empty raw folder, so --from on it later reads this read only."""
    if raw.is_dir():
        for old in raw.glob("*.json"):
            old.unlink()
