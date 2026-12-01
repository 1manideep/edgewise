"""The ``edgewise`` command line. Commands that serve, import or bench are added as they are built."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

import typer

from . import audit
from .grants import (
    GrantError,
    Home,
    grant_for_store,
    grant_status,
    list_agents,
    list_grants,
    new_agent,
    revoke,
)
from .scope import ScopeError
from .store import StoreError

app = typer.Typer(
    no_args_is_help=True, add_completion=False, help="Least-privilege context for agents, on Relate."
)
agent_app = typer.Typer(no_args_is_help=True, help="Agent identities.")
grant_app = typer.Typer(no_args_is_help=True, help="Grants: one agent, one scope, one store, an expiry.")
audit_app = typer.Typer(no_args_is_help=True, help="The hash-chained audit log.")
app.add_typer(agent_app, name="agent")
app.add_typer(grant_app, name="grant")
app.add_typer(audit_app, name="audit")

HomeOpt = Annotated[
    Path | None, typer.Option("--home", help="State folder (default $EDGEWISE_HOME or ./.edgewise).")
]


def _fail(message: str) -> None:
    typer.echo(message, err=True)
    raise typer.Exit(1)


def parse_ttl(text: str) -> float:
    """``90s``, ``30m``, ``8h`` or ``2d``."""
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([smhd])\s*", text)
    if not m or float(m.group(1)) <= 0:
        raise typer.BadParameter("use a positive number with s, m, h or d, like 8h")
    return float(m.group(1)) * {"s": 1, "m": 60, "h": 3600, "d": 86400}[m.group(2)]


@agent_app.command("add")
def agent_add(name: str, home: HomeOpt = None) -> None:
    """Create a new agent identity (an Ed25519 key, kept in the home folder)."""
    try:
        identity = new_agent(Home(home), name)
    except GrantError as e:
        _fail(str(e))
    typer.echo(f"{name}  {identity.fingerprint}")


@agent_app.command("list")
def agent_list(home: HomeOpt = None) -> None:
    for name, fingerprint in list_agents(Home(home)):
        typer.echo(f"{name}  {fingerprint}")


@grant_app.command("issue")
def grant_issue(
    agent: Annotated[str, typer.Option(help="Agent name; created if it does not exist.")],
    scope: Annotated[Path, typer.Option(help="Scope file, like scopes/open.toml.")],
    store: Annotated[Path, typer.Option(help="The .rl store this grant is for.")] = Path("data/demo.rl"),
    ttl: Annotated[str, typer.Option(help="Time to live, like 8h.")] = "8h",
    human: Annotated[str, typer.Option(help="Who grants it, recorded in the token.")] = "owner",
    home: HomeOpt = None,
) -> None:
    """Issue a grant and save it under the home folder."""
    h = Home(home)
    try:
        grant = grant_for_store(
            h, store, agent=agent, scope_path=scope, ttl_seconds=parse_ttl(ttl), human=human
        )
    except (GrantError, ScopeError, StoreError, OSError) as e:
        _fail(str(e))
    expires = datetime.fromtimestamp(grant.expires_at, UTC).replace(microsecond=0).isoformat()
    typer.echo(f"grant  {h.grant_path(agent, grant.scope_id)}")
    typer.echo(f"token  {grant.token_id}")
    typer.echo(f"scope  {grant.scope_id}  expires {expires}")


@grant_app.command("list")
def grant_list(home: HomeOpt = None) -> None:
    h = Home(home)
    for g in list_grants(h):
        expires = datetime.fromtimestamp(g.expires_at, UTC).replace(microsecond=0).isoformat()
        typer.echo(f"{g.agent}  {g.scope_id}  {grant_status(h, g)}  expires {expires}  token {g.token_id}")


@grant_app.command("revoke")
def grant_revoke(token_id: str, home: HomeOpt = None) -> None:
    """Revoke a grant by token id. Takes effect on the next call, also in running servers."""
    revoke(Home(home), token_id)
    typer.echo(f"revoked {token_id}")


@audit_app.command("verify")
def audit_verify(home: HomeOpt = None) -> None:
    """Replay the hash chain. Exits 1 if any line was edited, removed or reordered."""
    path = Home(home).audit_path
    check = audit.verify(path)
    if check.ok:
        typer.echo(f"ok: {check.entries} entries, chain intact ({path})")
        return
    _fail(f"BROKEN: the chain fails at entry {check.first_bad_line} of {check.entries} ({path})")
