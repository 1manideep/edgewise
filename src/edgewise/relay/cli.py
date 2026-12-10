"""``edgewise relay``: run the relay service, or make this computer a home base for one."""

from __future__ import annotations

import asyncio
import os
import secrets
import signal
import tempfile
from pathlib import Path
from typing import Annotated, NoReturn

import typer

from ..grants import GrantError, Home
from ..ports import require_free_port
from .protocol import HomeKey, Limits, ProtocolError, connect_url, relay_link

relay_app = typer.Typer(
    no_args_is_help=True,
    help="The relay: demo links for anyone, and links to your own home base, which keeps your data.",
)
link_app = typer.Typer(no_args_is_help=True, help="Links that work through a relay. Each is shown once.")
relay_app.add_typer(link_app, name="link")

HomeOpt = Annotated[
    Path | None, typer.Option("--home", help="State folder (default $EDGEWISE_HOME or ./.edgewise).")
]
RelayOpt = Annotated[str, typer.Option("--relay", help="The relay's URL, like https://relay.example.")]


def _fail(message: str) -> NoReturn:
    typer.echo(message, err=True)
    raise typer.Exit(1)


@relay_app.command("serve")
def serve(
    bind: Annotated[str, typer.Option("--host", help="Address to bind (0.0.0.0 in a container).")] = (
        "127.0.0.1"
    ),
    port: Annotated[int, typer.Option(help="Port (default $PORT, which Cloud Run sets, else 8820).")] = int(
        os.environ.get("PORT", "8820")
    ),
    demo: Annotated[
        Path | None, typer.Option(help="A demo links manifest, like deploy/demo-links.toml.")
    ] = None,
    store: Annotated[Path, typer.Option(help="The demo store, served read-only.")] = Path("data/demo.rl"),
    ui: Annotated[bool, typer.Option("--ui/--no-ui", help="Serve the status UI with the demo.")] = True,
    scopes: Annotated[Path, typer.Option(help="Scope files the UI lists.")] = Path("scopes"),
    bench: Annotated[Path | None, typer.Option(help="Bench results the UI shows.")] = None,
    trusted_proxies: Annotated[
        int, typer.Option(help="Proxies in front that append X-Forwarded-For (1 on Cloud Run).")
    ] = 0,
    public_host: Annotated[
        list[str] | None,
        typer.Option(
            help="A public name the service is reached by, like edgewise-demo-abc123.a.run.app (repeatable). "
            "It answers only to these and the loopback names (any other Host gets 421), and home bases "
            "sign them."
        ),
    ] = None,
    allow_home: Annotated[
        list[str] | None, typer.Option(help="Serve only these home ids (repeatable; default: any).")
    ] = None,
    home: HomeOpt = None,
) -> None:
    """Run the relay service: demo links (with --demo), relay links and the home hub, on one port."""
    import uvicorn

    from .logs import setup_logging
    from .service import build_service

    require_free_port(bind, port, "edgewise relay serve")
    setup_logging()
    if demo is not None and not store.is_file():
        _fail(f"{store}: no such store")
    state = Home(home or Path(tempfile.mkdtemp(prefix="edgewise-relay-")))
    try:
        service = build_service(
            home=state,
            demo_store=store if demo is not None else None,
            manifest=demo,
            ui=ui,
            scopes=scopes,
            bench=bench,
            trusted_proxies=trusted_proxies,
            hosts=public_host or None,
            allow=set(allow_home) if allow_home else None,
        )
    except (ValueError, GrantError) as e:
        _fail(str(e))
    setup_logging()  # building the MCP app sets up logging again; hold the noisy loggers back once more
    limits = service.limits
    typer.echo(f"Edgewise relay on http://{bind}:{port}  (Ctrl+C to stop)", err=True)
    uvicorn.run(
        service,
        host=bind,
        port=port,
        log_level="warning",
        access_log=False,
        proxy_headers=False,
        ws_max_size=6 * limits.max_response + 8192,
        ws_ping_interval=20,
        ws_ping_timeout=20,
        timeout_graceful_shutdown=5,
    )


@relay_app.command("pair")
def pair(
    rotate: Annotated[
        bool, typer.Option("--rotate", help="Make a new key: every relay link of this home stops working.")
    ] = False,
    home: HomeOpt = None,
) -> None:
    """Make this computer's home key (once) and show its home id. The key never leaves this computer."""
    path = HomeKey.path_in(Home(home).root)
    existed = path.exists()
    try:
        key = HomeKey.create(path, rotate=rotate)
    except ProtocolError as e:
        _fail(str(e))
    if rotate and existed:
        typer.echo("Made a new home key. Links made before this no longer work; make new ones.", err=True)
    typer.echo(key.home_id)


@link_app.command("add")
def link_add(
    grant: Annotated[Path, typer.Option(help="The grant this link opens.")],
    relay: RelayOpt,
    home: HomeOpt = None,
) -> None:
    """Make a link for a grant that works through the relay. The URL is shown once; only its hash is kept."""
    from ..mcp_server import Links
    from .home import RelayLinks

    h = Home(home)
    try:
        connect_url(relay)
        key = HomeKey.load(HomeKey.path_in(h.root))
        secret = Links(h).add(grant, secret=secrets.token_urlsafe(32))
    except (ProtocolError, GrantError, ValueError) as e:
        _fail(str(e))
    RelayLinks(h).add(secret)
    typer.echo(relay_link(relay, key.home_id, secret))


@link_app.command("list")
def link_list(home: HomeOpt = None) -> None:
    """Links that work through a relay: hash prefix, when made, and the grant each opens."""
    from ..mcp_server import Links
    from .home import RelayLinks

    h = Home(home)
    enabled = RelayLinks(h).hashes()
    for row in Links(h).list():
        if row["hash"] in enabled:
            typer.echo(f"{row['hash'][:12]}  {row['created']}  {row['grant']}")


@link_app.command("revoke")
def link_revoke(prefix: str, home: HomeOpt = None) -> None:
    """End links whose hash starts with PREFIX (at least 8 characters). The home base refuses them at once."""
    from ..mcp_server import Links
    from .home import RelayLinks

    h = Home(home)
    relay_links = RelayLinks(h)
    if len(prefix) < 8 or not any(x.startswith(prefix) for x in relay_links.hashes()):
        _fail("No relay link matches (give at least 8 characters of its hash).")
    removed = relay_links.remove(prefix)
    Links(h).remove(prefix)
    typer.echo(f"revoked {removed} link{'s' if removed != 1 else ''}")


@relay_app.command("connect")
def connect(
    relay: RelayOpt,
    store: Annotated[Path, typer.Option(help="Your .rl store. It stays on this computer.")],
    home: HomeOpt = None,
) -> None:
    """Make this computer the home base: dial out to the relay and answer its links. Opens no port."""
    from .home import HomeBase, make_app
    from .logs import quiet_noisy_loggers

    if not store.is_file():
        _fail(f"{store}: no such store")
    h = Home(home)
    try:
        connect_url(relay)
        key = HomeKey.load(HomeKey.path_in(h.root))
    except (ProtocolError, ValueError) as e:
        _fail(str(e))

    async def main() -> str:
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(sig, stop.set)
        app = make_app(store, h)
        quiet_noisy_loggers()
        base = HomeBase(app, h, relay, key=key, limits=Limits(), on_status=lambda s: typer.echo(s, err=True))
        return await base.run(stop)

    reason = asyncio.run(main())
    if reason != "stopped":
        _fail(reason)
    typer.echo("Home base stopped.", err=True)
