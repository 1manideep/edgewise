"""The ``edgewise`` command line. Commands that serve, import or bench are added as they are built."""

from __future__ import annotations

import json
import os
import re
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any, NamedTuple, NoReturn

import typer
from typer.core import TyperCommand, TyperGroup

from . import audit, clients, crew, ledger, memory, ports, ratchet, region, shares
from .adopt_cmd import register as register_adopt
from .anyrepo.commands import register as register_anyrepo
from .bench.commands import register as register_bench_v2
from .embed import embedder_for
from .export import ExportError, export_region
from .grants import (
    FileRevocationStore,
    Grant,
    GrantError,
    Home,
    grant_for_store,
    grant_status,
    list_agents,
    list_grants,
    new_agent,
    revoke,
    save_grant,
    scan_grants,
    verify_grant,
)
from .graphio import Workspace, dump_store, write_store
from .hosts import HostsError
from .install import install_app
from .ledger import LedgerError
from .linear.commands import register as register_linear
from .owner import (
    HOME_FILE,
    OwnerError,
    check_files,
    facts_about,
    ids_from_refused,
    known_scopes,
    life_settings,
    need_items,
    owner_rule_facts,
    read_rules,
    stored_region_views,
    stored_scopes,
    view_line,
)
from .owner import pin_ids as pin_rule_ids
from .ratchet import NarrowingError
from .region import Region, RegionError
from .relate_world.commands import register as register_world
from .relay.cli import relay_app
from .resources import shipped
from .schema import Schema, SchemaError
from .scope import ScopeError, compile_scope
from .store import Store, StoreError

if TYPE_CHECKING:
    import socket

    from .demo.worlds import World

app = typer.Typer(
    no_args_is_help=True, add_completion=False, help="Least-privilege context for agents, on Relate."
)
agent_app = typer.Typer(no_args_is_help=True, help="Agent identities.")
grant_app = typer.Typer(no_args_is_help=True, help="Grants: one agent, one scope, one store, an expiry.")
audit_app = typer.Typer(no_args_is_help=True, help="The hash-chained audit log.")
demo_app = typer.Typer(
    invoke_without_command=True,
    help="The made-up demo worlds. With no command: world v2 on one port, the UI and MCP links, no key.",
)
import_app = typer.Typer(no_args_is_help=True, help="Build a store from other data.")


class _ExportGroup(TyperGroup):
    """``edgewise export --grant <grant> <out.rl>`` is short for ``edgewise export region ...``."""

    def parse_args(self, ctx: Any, args: list[str]) -> list[str]:  # Any: Typer's context type is private
        if args and args[0] not in self.commands and args[0] not in ("--help", "-h"):
            args = ["region", *args]
        return super().parse_args(ctx, args)


export_app = typer.Typer(
    cls=_ExportGroup,
    no_args_is_help=True,
    help="Read a store out: one grant's region as its own store, or the whole graph as JSON.",
)
link_app = typer.Typer(no_args_is_help=True, help="Links for the HTTP server: one secret URL per grant.")
region_app = typer.Typer(
    no_args_is_help=True, help="Regions: the part of the graph each scope reaches, stored in the store."
)
bench_app = typer.Typer(
    no_args_is_help=True,
    help="The bench: its arms on the same questions (v1: run, report; v2: run-v2, report-v2).",
)
ledger_app = typer.Typer(
    no_args_is_help=True, help="The ledger: the audit chain as a Relate graph you can ask in Cypher."
)
world_app = typer.Typer(no_args_is_help=True, help="Demo worlds built from real public data.")
client_app = typer.Typer(
    no_args_is_help=True, help="AI clients: one agent, grant and link each, with a name and a hue for the UI."
)
app.add_typer(agent_app, name="agent")
app.add_typer(grant_app, name="grant")
app.add_typer(audit_app, name="audit")
app.add_typer(demo_app, name="demo")
app.add_typer(import_app, name="import")
app.add_typer(export_app, name="export")
app.add_typer(link_app, name="link")
app.add_typer(region_app, name="region")
app.add_typer(bench_app, name="bench")
app.add_typer(ledger_app, name="ledger")
app.add_typer(world_app, name="world")
app.add_typer(relay_app, name="relay")
memory_app = typer.Typer(no_args_is_help=True, help="The shared memory: notes the AI clients leave on nodes.")
share_app = typer.Typer(
    no_args_is_help=True, help="Shares: let one AI read the notes another wrote, on nodes it can already see."
)
app.add_typer(client_app, name="client")
app.add_typer(memory_app, name="memory")
app.add_typer(share_app, name="share")
tiles_app = typer.Typer(
    no_args_is_help=True, help="Tile sets: a grant's region cut into tiles, for briefs at a million items."
)
app.add_typer(tiles_app, name="tiles")
app.add_typer(install_app, name="install")

SchemaOpt = Annotated[Path, typer.Option("--schema", help="The schema the store is built from.")]
OutOpt = Annotated[Path, typer.Option("--out", help="The .rl store to create.")]
OverwriteOpt = Annotated[bool, typer.Option("--overwrite", help="Replace the store if it exists.")]
HomeOpt = Annotated[
    Path | None, typer.Option("--home", help="State folder (default $EDGEWISE_HOME or ./.edgewise).")
]
StoreOpt = Annotated[Path, typer.Option("--store", help="The .rl store.")]
AsOfOpt = Annotated[
    str | None,
    typer.Option("--as-of", help="Read the lifecycle as of this date or instant, like 2026-11-03."),
]
SetOpt = Annotated[
    list[str] | None,
    typer.Option("--set", help="A setting for this run only, like tags.inline=on (repeatable)."),
]
SettingsFileOpt = Annotated[
    Path | None, typer.Option("--settings", help="Read this settings file instead of <home>/edgewise.toml.")
]
WidenSettingsOpt = Annotated[
    bool,
    typer.Option("--widen", help="Let a --set or environment value that gives access through for this run."),
]
WidenRegionOpt = Annotated[
    bool,
    typer.Option(
        "--widen", help="Let items a lifted fence released join the region (the owner's explicit step)."
    ),
]
ScopesOpt = Annotated[Path, typer.Option("--scopes", help="Folder of scope files to look rules up in.")]
LedgerOpt = Annotated[
    Path | None, typer.Option("--ledger", help="The ledger file (default: ledger.rl in the home folder).")
]


def _fail(message: str) -> NoReturn:
    typer.echo(message, err=True)
    raise typer.Exit(1)


def _locked(error: BaseException) -> bool:
    """Whether ``error``, or an error that caused it, is Relate refusing a writer because another process
    has the store open: a running server (edgewise demo, serve, host or ui) once its first call opened it."""
    seen: BaseException | None = error
    while seen is not None:
        if "storage locked" in str(seen):
            return True
        seen = seen.__cause__ or seen.__context__
    return False


def _busy(store: Path, needs: str, *, also: str = "") -> str:
    """One sentence for a write a running server's hold on ``store`` refuses: what is going on and what
    to do. The lock itself is right; only the words were not."""
    return (
        f"A running Edgewise server (edgewise demo, serve, host or ui) has {store} open, and {needs} must "
        f"write to it, which needs the store to itself: stop that server (Ctrl+C), run this command "
        f"again, then start the server again{also}."
    )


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
    scope: Annotated[Path, typer.Option(help="Scope file, like scopes/v2/qa.toml.")],
    store: Annotated[
        Path, typer.Option(help="The .rl store this grant is for (default: world v2, data/demo-v2.rl).")
    ] = Path("data/demo-v2.rl"),
    ttl: Annotated[str, typer.Option(help="Time to live, like 8h.")] = "8h",
    human: Annotated[str, typer.Option(help="Who grants it, recorded in the token.")] = "owner",
    write: Annotated[
        bool, typer.Option("--write", help="Also allow remember: short notes on nodes it was shown.")
    ] = False,
    brief: Annotated[
        bool, typer.Option("--brief", help="Also allow brief: the evidence for a question in one call.")
    ] = False,
    propose: Annotated[
        bool,
        typer.Option(
            "--propose",
            help="Also allow propose: the agent may suggest that an item be marked outdated, replaced, "
            "tagged, named or flagged. A suggestion changes nothing until you accept it.",
        ),
    ] = False,
    home: HomeOpt = None,
) -> None:
    """Issue a grant and save it under the home folder. Issuing again for the same agent and scope
    revokes the token the grant replaces, and says which."""
    h = Home(home)
    try:
        grant = grant_for_store(
            h,
            shipped(store),
            agent=agent,
            scope_path=shipped(scope),
            ttl_seconds=parse_ttl(ttl),
            human=human,
            write=write,
            brief=brief,
            propose=propose,
            save=False,
        )
        replaced = save_grant(h, grant)
    except (GrantError, ScopeError, StoreError, RegionError, OSError) as e:
        if _locked(e):
            _fail(_busy(store, f"the first grant on {scope.name} (its region is stored once)"))
        _fail(str(e))
    expires = datetime.fromtimestamp(grant.expires_at, UTC).replace(microsecond=0).isoformat()
    typer.echo(f"grant  {h.grant_path(agent, grant.scope_id, grant.store_id)}")
    typer.echo(f"token  {grant.token_id}")
    typer.echo(f"scope  {grant.scope_id}  expires {expires}")
    typer.echo(f"region {grant.region_id}")
    if grant.can_write or brief or propose:
        typer.echo(f"tools  {', '.join(grant.tools)}")
    _replaced(replaced)


def _replaced(token_id: str | None) -> None:
    """Say which token a re-issue revoked: the one the grant file held until now."""
    if token_id is not None:
        typer.echo(f"revoked {token_id}  (the token this grant replaces)")


@grant_app.command("list")
def grant_list(home: HomeOpt = None) -> None:
    """Every grant with its status; then any file in grants/ that is not a valid grant, with why."""
    h = Home(home)
    good, bad = scan_grants(h)
    for g in good:
        expires = datetime.fromtimestamp(g.expires_at, UTC).replace(microsecond=0).isoformat()
        typer.echo(f"{g.agent}  {g.scope_id}  {grant_status(h, g)}  expires {expires}  token {g.token_id}")
    for item in bad:
        typer.echo(item.line)


def _known_tokens(h: Home) -> set[str]:
    """The token ids this home can name: each token in the chain of every grant file it holds (in its
    grants folder, and the files its links open), and each token its audit log has seen."""
    from .mcp_server import Links

    files = [*(h.root / "grants").glob("*.token"), *(Path(row["grant"]) for row in Links(h).list())]
    known: set[str] = set()
    for path in files:
        try:
            known.update(Grant.load(path).token.chain)
        except (GrantError, OSError):
            continue  # not a grant: it names no token
    # A damaged log (audit verify says how) names nothing; the grant files still name their tokens.
    with suppress(OSError, ValueError, KeyError):
        known.update(r.token_id for r in audit.read_receipts(h.audit_path))
    return known


@grant_app.command("revoke")
def grant_revoke(token_id: str, home: HomeOpt = None) -> None:
    """Revoke a grant by token id, as grant list shows it. Takes effect on the next call, also in running
    servers. An id this home does not know fails and revokes nothing."""
    h = Home(home)
    if token_id not in _known_tokens(h):
        _fail(
            f"No grant this home knows has token {token_id!r}, so nothing was revoked. "
            "edgewise grant list shows each grant's token."
        )
    if FileRevocationStore(h.revoked_path).is_any_token_revoked([token_id]):
        typer.echo(f"{token_id} was already revoked")
        return
    revoke(h, token_id)
    typer.echo(f"revoked {token_id}")


@audit_app.command("verify")
def audit_verify(
    checkpoint: Annotated[
        str | None,
        typer.Option(
            help="A checkpoint an earlier verify printed (N:HASH), kept somewhere else. Fails if the log "
            "no longer holds it: the one rollback a home cannot see by itself."
        ),
    ] = None,
    home: HomeOpt = None,
    ledger_file: LedgerOpt = None,
) -> None:
    """Check the log: the hash chain, its signed head and the answers it vouches for. Exits 1, with the
    reason, if an entry was edited, removed, reordered, cut off or forged, or an answer was changed.
    Then check that the ledger agrees with the log entry by entry: exits 1 if it says anything the log
    does not."""
    path = Home(home).audit_path
    try:
        at = audit.parse_checkpoint(checkpoint) if checkpoint is not None else None
    except ValueError as e:
        _fail(str(e))
    check = audit.verify(path, checkpoint=at)
    if not check.ok:
        _fail(f"BROKEN: {check.reason} ({path})")
    typer.echo(f"ok: {check.entries} entries, chain intact ({path})")
    if check.checkpoint is not None:
        typer.echo(
            f"checkpoint {check.checkpoint} (keep it outside this home; verify --checkpoint checks it)"
        )
    _verify_ledger(Home(home), ledger_file)


def _verify_ledger(h: Home, ledger_file: Path | None) -> None:
    """The ledger's line, after the log's own: run only once the log has passed its check."""
    where = ledger_file or ledger.default_path(h)
    try:
        mirror = ledger.check(h, ledger_file)
    except LedgerError as e:
        _fail(f"BROKEN: {e}")
    if not mirror.exists:
        typer.echo(f"no ledger yet at {where}: edgewise ledger sync makes it")
        return
    if not mirror.ok:
        _fail(f"BROKEN: the ledger disagrees with the chain: {mirror.problem} ({where})")
    behind = (
        f"; the newest {mirror.behind} are not mirrored yet (edgewise ledger sync)" if mirror.behind else ""
    )
    agreed = f"{mirror.mirrored} of {mirror.entries} entries"
    typer.echo(f"ok: the ledger agrees with the chain, {agreed}{behind} ({where})")


AUDIT_SEAL_NEEDS_YES = "Sealing needs a yes: run it in a terminal, or pass --yes after reading what it signs."


@audit_app.command("seal")
def audit_seal(
    yes: Annotated[bool, typer.Option("--yes", help="Sign without the prompt.")] = False,
    home: HomeOpt = None,
) -> None:
    """Sign the log's head as it stands now: for a log from before signed heads, or after a writer
    stopped between an entry and its head. Whatever the log holds becomes vouched for, so read it first."""
    path = Home(home).audit_path
    check = audit.verify(path)
    if check.ok:
        typer.echo(f"Nothing to seal: {check.entries} entries, chain intact ({path}).")
        return
    typer.echo(f"Now: {check.reason}.")
    if not yes:
        if not _interactive():
            _fail(AUDIT_SEAL_NEEDS_YES)
        answer = typer.prompt(
            "Sign the log as it stands? [y/N]", default="", show_default=False, prompt_suffix=" "
        )
        if answer.strip().lower() not in ("y", "yes"):
            _fail("Not sealed.")
    try:
        count, last = audit.seal(path)
    except (audit.AuditError, GrantError, OSError) as e:
        _fail(str(e))
    after = audit.verify(path)
    if not after.ok:
        _fail(f"Sealed {count} entries, but the log still fails: {after.reason} ({path})")
    typer.echo(f"Sealed {count} entries; the head names {last[:12]}. edgewise audit verify now passes.")


@ledger_app.command("sync")
def ledger_sync(
    store: Annotated[
        list[Path] | None,
        typer.Option(
            "--store", help="A store the receipts came from (repeat for more). Default data/demo.rl."
        ),
    ] = None,
    home: HomeOpt = None,
    ledger_file: LedgerOpt = None,
) -> None:
    """Mirror the audit entries the ledger does not hold yet. Only an intact chain is mirrored."""
    stores = [shipped(p) for p in (store or [Path("data/demo.rl")])]
    try:
        done = ledger.sync(Home(home), stores, ledger_file)
    except LedgerError as e:
        _fail(str(e))
    typer.echo(
        f"ledger: {done.added} new entries ({done.steps} walker steps in {done.walks} walks), "
        f"{done.entries} in all ({done.path})"
    )


def _table(rows: list[dict[str, object]]) -> None:
    if not rows:
        typer.echo("(no rows)")
        return
    cols = list(rows[0])
    cells = [[("" if r.get(c) is None else str(r.get(c))) for c in cols] for r in rows]
    widths = [max(len(c), *(len(row[i]) for row in cells)) for i, c in enumerate(cols)]
    typer.echo("  ".join(c.ljust(w) for c, w in zip(cols, widths, strict=True)).rstrip())
    for row in cells:
        typer.echo("  ".join(v.ljust(w) for v, w in zip(row, widths, strict=True)).rstrip())


@ledger_app.command("touched")
def ledger_touched(home: HomeOpt = None, ledger_file: LedgerOpt = None) -> None:
    """Every node any agent was shown, by project and label. A project nobody touched shows 0."""
    try:
        _table(ledger.touched_by_project(ledger_file or ledger.default_path(Home(home))))
    except LedgerError as e:
        _fail(str(e))


@ledger_app.command("query")
def ledger_query(
    cypher: Annotated[str, typer.Argument(help="A Cypher statement, run read only.")],
    home: HomeOpt = None,
    ledger_file: LedgerOpt = None,
) -> None:
    """Run one Cypher statement on the ledger, read only, and print the rows."""
    try:
        _table(ledger.query(ledger_file or ledger.default_path(Home(home)), cypher))
    except LedgerError as e:
        _fail(str(e))


def _build(ws: Workspace, out: Path, schema_path: Path, overwrite: bool, store_id: str | None = None) -> None:
    try:
        schema = Schema.load(schema_path)
        if out.exists():
            if not overwrite:
                _fail(f"{out} already exists; pass --overwrite to replace it")
            out.unlink()
        embedder = embedder_for(schema.store.embedding_model, schema.store.embedding_dimensions)
        write_store(ws, out, schema, embedder, store_id=store_id)
        with Store.open(out) as store:
            counts = store.counts()
    except (SchemaError, StoreError, ValueError, OSError) as e:
        _fail(str(e))
    nodes = ", ".join(f"{n} {label}" for label, n in counts["nodes"].items() if n)
    typer.echo(f"{out}: {nodes}; {sum(counts['edges'].values())} edges")


@demo_app.command("generate")
def demo_generate(
    seed: Annotated[int, typer.Option(help="The random seed; the same seed gives the same workspace.")] = 7,
    out: Annotated[
        Path | None,
        typer.Option("--out", help="The .rl store to create (v1: data/demo.rl, v2: data/demo-v2.rl)."),
    ] = None,
    mirror: Annotated[
        Path | None,
        typer.Option(
            help="Folder for the markdown mirror (v1: data/demo-graph, v2 at scale 1: data/demo-v2-graph)."
        ),
    ] = None,
    schema: Annotated[
        Path | None,
        typer.Option("--schema", help="The schema (v1: edgewise.schema.toml, v2: world-v2.schema.toml)."),
    ] = None,
    scopes: Annotated[
        Path, typer.Option(help="v1: store the region of every scope file here that fits the schema.")
    ] = Path("scopes"),
    overwrite: OverwriteOpt = False,
    world: Annotated[
        str,
        typer.Option(help="v1: the 285-node demo. v2: the bench's 3,949-node world with a private project."),
    ] = "v1",
    scale: Annotated[
        float,
        typer.Option(help="v2 only: multiplies the filler (0.25 is about 1,000 nodes, 25 about 100,000)."),
    ] = 1.0,
) -> None:
    """Build a made-up demo workspace, the regions of its scopes, and its markdown mirror."""
    from .demo.firstrun import fetch_model, model_on_disk, quiet_token_nudge, schema_model
    from .embed import EmbedderUnavailable

    quiet_token_nudge()
    if world in ("v1", "v2") and not model_on_disk():
        default = "world-v2.schema.toml" if world == "v2" else "edgewise.schema.toml"
        try:
            fetch_model(*schema_model(schema or Path(default)), _say)
        except (EmbedderUnavailable, SchemaError, OSError) as e:
            _fail(str(e))
    if world == "v2":
        from .bench.commands import generate_v2_command

        generate_v2_command(
            seed=seed, scale=scale, out=out, mirror=mirror, schema=schema, overwrite=overwrite
        )
        return
    if world != "v1":
        _fail(f"unknown world {world!r}; use v1 or v2")
    if scale != 1.0:
        _fail("--scale is for --world v2")
    from .demo.generate import build_workspace, write_mirror

    schema = shipped(schema or Path("edgewise.schema.toml"))
    mirror = mirror or Path("data/demo-graph")
    ws = build_workspace(seed)
    out = out or Path("data/demo.rl")
    _build(ws, out, schema, overwrite, store_id=f"demo-seed-{seed}")
    _report_added(out, region.add(out, sorted(shipped(scopes).glob("*.toml"))), refresh=False)
    write_mirror(ws.to_json(Schema.load(schema)), mirror, Schema.load(schema))
    typer.echo(f"{mirror}: markdown mirror written")


@demo_app.command("pawl-sim")
def demo_pawl_sim(
    seed: Annotated[int, typer.Option(help="The random seed; the same seed gives the same board.")] = 11,
    out: Annotated[Path, typer.Option(help="Folder for board.json, whole.rl and crew.rl.")] = Path(
        "data/pawl-sim"
    ),
    schema: SchemaOpt = Path("pawl.schema.toml"),
    overwrite: OverwriteOpt = False,
) -> None:
    """Build the simulated Pawl board and its two stores: the whole board, and the crew projects only."""
    from .bench.pawl import build_sim

    if not overwrite and any((out / n).exists() for n in ("whole.rl", "crew.rl")):
        _fail(f"{out} already has stores; pass --overwrite to replace them.")
    for name in ("whole.rl", "crew.rl"):
        (out / name).unlink(missing_ok=True)
    try:
        paths = build_sim(out, schema, seed=seed)
    except (SchemaError, StoreError, ValueError, OSError) as e:
        _fail(str(e))
    for name in ("whole", "crew"):
        with Store.open(paths[name]) as st:
            counts = st.counts()
        nodes = ", ".join(f"{n} {label}" for label, n in counts["nodes"].items() if n)
        typer.echo(f"{paths[name]}: {nodes}; {sum(counts['edges'].values())} edges")


@import_app.command("json")
def import_json(
    file: Path, out: OutOpt, schema: SchemaOpt = Path("edgewise.schema.toml"), overwrite: OverwriteOpt = False
) -> None:
    """Import a JSON graph in the canonical form (see `edgewise export json`)."""
    from .importers.jsonfile import read_json

    try:
        ws = read_json(file)
    except (ValueError, OSError) as e:
        _fail(str(e))
    _build(ws, out, schema, overwrite)


@import_app.command("markdown")
def import_markdown(
    folder: Path,
    out: OutOpt,
    schema: SchemaOpt = Path("edgewise.schema.toml"),
    overwrite: OverwriteOpt = False,
) -> None:
    """Import a folder of markdown: Edgewise mirror files exactly, other files as linked Docs."""
    from .importers.markdown import read_markdown

    try:
        ws = read_markdown(folder)
    except (ValueError, OSError) as e:
        _fail(str(e))
    _build(ws, out, schema, overwrite)


@import_app.command("pawl")
def import_pawl(
    out: OutOpt = Path("~/.edgewise-private/pawl.rl"),
    project: Annotated[
        list[str] | None, typer.Option(help="Only these project keys (repeat the option).")
    ] = None,
    schema: SchemaOpt = Path("edgewise.schema.toml"),
    overwrite: OverwriteOpt = False,
    rich: Annotated[
        bool, typer.Option("--rich", help="Keep comments, parents and mentions (uses pawl.schema.toml).")
    ] = False,
) -> None:
    """Import a Pawl board, read-only, from PAWL_URL with PAWL_KEY. The store must be outside any git repo."""
    from .importers.pawl import PawlClient, PawlError, fetch_pawl, inside_git_repo

    target = out.expanduser()
    repo = inside_git_repo(target)
    if repo is not None:
        _fail(f"Refusing to write a Pawl store inside the git repository {repo}. Use a path outside it.")
    try:
        client = PawlClient(os.environ.get("PAWL_URL", ""), os.environ.get("PAWL_KEY", ""))
        ws = fetch_pawl(client, project or None, rich=rich)
    except PawlError as e:
        _fail(str(e))
    if rich and schema == Path("edgewise.schema.toml"):
        schema = Path("pawl.schema.toml")
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    _build(ws, target, schema, overwrite)


@export_app.command("json")
def export_json(
    store: Path, out: Annotated[Path | None, typer.Option(help="Write here instead of printing.")] = None
) -> None:
    """Write a store's graph as canonical JSON (the form `edgewise import json` reads)."""
    try:
        with Store.open(store) as st:
            text = json.dumps(dump_store(st), indent=1, ensure_ascii=False)
    except StoreError as e:
        _fail(str(e))
    if out is None:
        typer.echo(text)
    else:
        out.write_text(text + "\n", encoding="utf-8")


@export_app.command("region")
def export_region_cmd(
    out: Annotated[Path, typer.Argument(help="The .rl file to write.")],
    grant: Annotated[
        str, typer.Option(help="A grant file, or an agent that holds one active grant on the store.")
    ],
    store: StoreOpt = Path("data/demo.rl"),
    home: HomeOpt = None,
) -> None:
    """One grant's region as its own .rl file, for a sandboxed or offline agent. The same grant opens it.

    It holds the members with their visible properties, the allowed links between them, and the region."""
    h = Home(home)
    try:
        g, grant_file = _export_grant(grant, shipped(store), h)
        done = export_region(shipped(store), g, h, out)
    except (ExportError, GrantError, RegionError, ScopeError, StoreError, OSError) as e:
        _fail(str(e))
    total = sum(done.nodes.values())
    typer.echo(f"{done.path}  region {done.region.id} of {g.agent}'s grant, {total} nodes")
    typer.echo(f"  nodes: {_counts(done.nodes) if done.nodes else 'none'}")
    typer.echo(f"  links: {_counts(done.links) if done.links else 'none'}")
    left_out = [f"{label}.{p}" for label, props in done.hidden.items() for p in props]
    typer.echo(f"  left out: {', '.join(left_out) if left_out else 'no property'}")
    if done.facts:
        typer.echo(f"  facts: {done.facts} (the region's lifecycle view, for its members)")
    typer.echo(f"  serve it: edgewise serve --store {done.path} --grant {grant_file}")


@export_app.command("notes")
def export_notes_cmd(
    out: Annotated[Path, typer.Argument(help="The folder to write; it must not exist yet.")],
    scope: Annotated[Path, typer.Option(help="The scope file whose stored region becomes the notes.")],
    store: StoreOpt = Path("data/demo-v2.rl"),
) -> None:
    """One scope's region as a folder of markdown notes, the way a team keeps notes in Obsidian.

    One note per item: front matter, title, a summary line, the text and [[wiki links]] to the other
    notes. Nothing outside the region is written. The same store and scope give the same bytes."""
    from .notes_folder import NotesError, export_notes

    try:
        done = export_notes(store, scope, out)
    except (NotesError, RegionError, ScopeError, StoreError, OSError) as e:
        _fail(str(e))
    typer.echo(f"{out}  region {done.region}: {done.files} notes, {done.bytes:,} bytes")
    typer.echo(f"  sha256 {done.sha256}")


def _export_grant(value: str, store: Path, home: Home) -> tuple[Grant, Path]:
    """The grant ``--grant`` names, and its file: a grant file, or an agent with one grant on the store
    that is active (or one grant only, whose status the export then reports)."""
    path = Path(value)
    if path.is_file():
        return Grant.load(path), path
    with Store.open(store, read_only=True) as st:
        held = [g for g in list_grants(home) if g.agent == value and g.store_id == st.meta.store_id]
    active = [g for g in held if grant_status(home, g) == "active"]
    picked = active if active else held
    if len(picked) == 1:
        return picked[0], home.grant_path(picked[0].agent, picked[0].scope_id, picked[0].store_id)
    if not held:
        _fail(f"{value} is neither a grant file nor an agent with a grant on {store}.")
    if not active:
        _fail(f"{value} holds no active grant on {store}; issue a new one to export its region.")
    files = ", ".join(str(home.grant_path(g.agent, g.scope_id, g.store_id)) for g in active)
    _fail(f"{value} holds {len(active)} active grants on {store}; pass one grant file: {files}.")


# Regions ---------------------------------------------------------------------------------------------


def _counts(counts: dict[str, int]) -> str:
    return ", ".join(f"{label} {n}" for label, n in counts.items())


def _scope_files(files: list[Path] | None, all_in: Path | None) -> list[Path]:
    chosen = list(files or [])
    if all_in is not None:
        chosen += sorted(all_in.glob("*.toml"))
    if not chosen:
        _fail("Name scope files, or pass --all with a folder of them.")
    return chosen


def _report_added(store: Path, added: list[region.Added], *, refresh: bool) -> None:
    with Store.open(store) as st:
        for a in added:
            if a.region is None:
                typer.echo(f"{a.file.name}  skipped: {a.note}")
                continue
            sizes = _counts(region.sizes(st, a.region.id))
            if not a.written:
                typer.echo(f"{a.region.id}  already stored: {a.region.members} nodes ({sizes})")
            elif a.drift is None:
                typer.echo(f"{a.region.id}  added: {a.region.members} nodes ({sizes})")
            else:
                d = a.drift
                typer.echo(
                    f"{a.region.id}  {'refreshed' if refresh else 'rewritten'}: {a.region.members} nodes; "
                    f"{len(d.joined)} joined, {len(d.left)} left, {len(d.moved)} at a new depth"
                )
                for word, ids in (("joined", d.joined), ("left", d.left), ("released", d.released)):
                    if ids:
                        typer.echo(f"  {word}: {_counts(region.by_label(ids, st))}")
            if a.note:
                typer.echo(f"  {a.note}")


@region_app.command("add")
def region_add(
    files: Annotated[list[Path] | None, typer.Argument(help="Scope files.")] = None,
    store: StoreOpt = Path("data/demo.rl"),
    all_in: Annotated[
        Path | None, typer.Option("--all", help="Every scope file in this folder that fits the store.")
    ] = None,
    widen: WidenRegionOpt = False,
    home: HomeOpt = None,
) -> None:
    """Compute and store the region of each scope that is not stored yet. Run it before serving."""
    try:
        added = region.add(store, _scope_files(files, all_in), widen=widen, home=Home(home))
    except (RegionError, StoreError) as e:
        _fail(_busy(store, "region add") if _locked(e) else str(e))
    _report_added(store, added, refresh=False)


@region_app.command("refresh")
def region_refresh(
    files: Annotated[list[Path] | None, typer.Argument(help="Scope files.")] = None,
    store: StoreOpt = Path("data/demo.rl"),
    all_in: Annotated[
        Path | None, typer.Option("--all", help="Every scope file in this folder that fits the store.")
    ] = None,
    widen: WidenRegionOpt = False,
    home: HomeOpt = None,
) -> None:
    """Recompute regions from today's data and say which nodes joined or left. Run it after an import.

    Items a lifted fence released stay out, and are counted, until you run it again with --widen."""
    try:
        added = region.add(store, _scope_files(files, all_in), refresh=True, widen=widen, home=Home(home))
    except (RegionError, StoreError) as e:
        _fail(_busy(store, "region refresh") if _locked(e) else str(e))
    _report_added(store, added, refresh=True)


def _users(home: Home, st: Store, region_id: str) -> list[str]:
    """The grants in ``home`` on this store that use ``region_id``, as ``agent (status)``."""
    return [
        f"{g.agent} ({grant_status(home, g)})"
        for g in list_grants(home)
        if g.store_id == st.meta.store_id and g.region_id == region_id
    ]


@region_app.command("list")
def region_list(store: StoreOpt = Path("data/demo.rl"), home: HomeOpt = None) -> None:
    """Every region stored in the store: its rule, its size by label, and the grants that use it."""
    h = Home(home)
    try:
        with Store.open(store) as st:
            for r in region.all_regions(st):
                where = (
                    f"from {', '.join(r.start)}, depth {r.depth}" if r.start else "every node of its labels"
                )
                sizes = _counts(region.sizes(st, r.id))
                typer.echo(f"{r.id}  {where}")
                typer.echo(f"  {r.members} nodes: {sizes}")
                typer.echo(f"  grants: {', '.join(_users(h, st, r.id)) or 'none'}")
    except StoreError as e:
        _fail(str(e))


@region_app.command("verify")
def region_verify(
    store: StoreOpt = Path("data/demo.rl"), scopes: ScopesOpt = Path("scopes"), home: HomeOpt = None
) -> None:
    """Recompute every stored region from its rule and compare. Exits 1 if any has drifted."""
    drifted = False
    try:
        with Store.open(store) as st:
            known = known_scopes(st, Home(home), scopes)
            for r in region.all_regions(st):
                scope = known.get(r.id)
                if scope is None:
                    typer.echo(f"{r.id}  no scope file or grant has this rule; pass --scopes to check it")
                    continue
                d = region.drift(st, scope)
                if d.none:
                    typer.echo(f"{r.id}  ok: {r.members} nodes match the rule")
                    continue
                drifted = True
                typer.echo(
                    f"{r.id}  DRIFT: {len(d.joined)} would join, {len(d.left)} would leave, "
                    f"{len(d.moved)} at a new depth. Run edgewise region refresh."
                )
    except (StoreError, RegionError) as e:
        _fail(str(e))
    if drifted:
        raise typer.Exit(1)


@region_app.command("remove")
def region_remove(region_id: str, store: StoreOpt = Path("data/demo.rl"), home: HomeOpt = None) -> None:
    """Delete a stored region that no active grant uses."""
    h = Home(home)
    try:
        with Store.open(store, read_only=False) as st:
            active = [u for u in _users(h, st, region_id) if u.endswith("(active)")]
            if active:
                _fail(f"{region_id} is in use by {', '.join(active)}. Revoke those grants first.")
            if not region.remove(st, region_id):
                _fail(f"No region {region_id} in {store}.")
    except StoreError as e:
        _fail(str(e))
    typer.echo(f"removed {region_id}")


@app.command("who-can-see")
def who_can_see(
    node_id: str,
    store: StoreOpt = Path("data/demo.rl"),
    scopes: ScopesOpt = Path("scopes"),
    home: HomeOpt = None,
) -> None:
    """Every region that sees a node, the grants that use each, and the path from a start node."""
    h = Home(home)
    try:
        with Store.open(store) as st:
            sightings = region.who_can_see(st, node_id, known_scopes(st, h, scopes), home=h)
            typer.echo(f"{node_id} is seen by {len(sightings)} region{'s' if len(sightings) != 1 else ''}.")
            for sight in sightings:
                r: Region = sight.region
                users = ", ".join(_users(h, st, r.id)) or "none"
                if r.start is None:
                    typer.echo(f"{r.id} (grants: {users}): every {st.schema.label_of(node_id)}.")
                    continue
                typer.echo(f"{r.id} (grants: {users}), depth {sight.depth}:")
                typer.echo(f"  {sight.path.text() if sight.path else 'no scope file or grant has this rule'}")
    except (StoreError, RegionError) as e:
        _fail(str(e))


@app.command("why-not")
def why_not(
    node_id: str,
    agent: Annotated[str, typer.Option(help="The agent to explain.")],
    store: StoreOpt = Path("data/demo.rl"),
    home: HomeOpt = None,
) -> None:
    """The first rule that keeps a node from an agent, for each of its grants on the store."""
    h = Home(home)
    try:
        with Store.open(store) as st:
            grants = [g for g in list_grants(h) if g.agent == agent and g.store_id == st.meta.store_id]
            if not grants:
                _fail(f"{agent} holds no grant on {store}.")
            for g in grants:
                status = grant_status(h, g)
                if status != "active":
                    typer.echo(f"{g.scope_id}: the grant is {status}, so {agent} sees nothing through it.")
                    continue
                scope = compile_scope(g.scope(), st.schema)
                typer.echo(f"{g.scope_id}: {region.why_not(st, scope, node_id, home=h)}")
    except (StoreError, RegionError, ScopeError, GrantError) as e:
        _fail(str(e))


@app.command("ratchet")
def ratchet_grant(
    agent: Annotated[str, typer.Option("--agent", help="The agent whose grant to narrow.")],
    since: Annotated[
        str,
        typer.Option(
            "--since",
            help="How far back to read its calls: 30d, 7d or 24h. A long window keeps what it needs now "
            "and then.",
        ),
    ] = "30d",
    scope_id: Annotated[
        str | None,
        typer.Option("--scope", help="Which grant, when the agent holds more than one on the store."),
    ] = None,
    store: StoreOpt = Path("data/demo.rl"),
    home: HomeOpt = None,
    ledger_file: LedgerOpt = None,
    yes: Annotated[bool, typer.Option("--yes", help="Issue the narrower grant without asking.")] = False,
) -> None:
    """Compare what an agent's grant allows with what it used, and propose a narrower grant. It is issued
    only on your yes, as a Ratchet attenuation, and the old grant stops working. It learns from the last
    30 days by default: a grant narrowed to one quiet day would refuse what the agent needs next week. A
    server loads the narrower grant when it starts."""
    h = Home(home)
    path = shipped(store)
    try:
        window = ratchet.parse_since(since)
        with Store.open(path, read_only=True) as st:
            store_id = st.meta.store_id
        grants = [
            g
            for g in list_grants(h)
            if g.agent == agent and g.store_id == store_id and scope_id in (None, g.scope_id)
        ]
        if not grants:
            _fail(f"{agent} holds no grant on {store}{f' for the scope {scope_id}' if scope_id else ''}.")
        if len(grants) > 1:
            names = ", ".join(sorted(g.scope_id for g in grants))
            _fail(
                f"{agent} holds grants for more than one scope on {store} ({names}). Pick one with --scope."
            )
        grant = grants[0]
        status = grant_status(h, grant)
        if status != "active":
            _fail(f"The {grant.scope_id} grant of {agent} is {status}, so there is nothing to narrow.")
        ledger_path = ledger_file or ledger.default_path(h)
        ledger.sync(h, [path], ledger_path)
        mirror = ledger.check(h, ledger_path)
        if not mirror.ok:
            _fail(
                f"The ledger disagrees with the audit chain ({mirror.problem}), so the ratchet will not "
                "learn from it. Run: edgewise audit verify"
            )
        found = ratchet.calls(ledger_path, grant, ratchet.now() - window)
        with Store.open(path, read_only=True) as st:
            proposal = ratchet.propose(st, grant.scope(), found)
    except (StoreError, RegionError, ScopeError, GrantError, LedgerError, NarrowingError) as e:
        _fail(str(e))
    typer.echo(ratchet.render(proposal, agent, since), nl=False)
    if proposal.new is None:
        return
    question = f"\nIssue this narrower grant to {agent}? The current one stops working."
    try:
        agreed = yes or typer.confirm(question, default=False)
    except typer.Abort:
        agreed = False
    if not agreed:
        typer.echo("Nothing was issued.")
        return
    note = (
        f"Narrowed by edgewise ratchet from what {agent} used in the {ratchet.span_words(since)} "
        f"to {ratchet.now().date().isoformat()}."
    )
    try:
        narrowed = ratchet.issue(h, path, grant, proposal, note=note)
    except (StoreError, RegionError, ScopeError, GrantError, NarrowingError) as e:
        _fail(str(e))
    typer.echo(
        f"Issued. {agent}'s grant now covers {len(proposal.after):,} nodes, from {len(proposal.before):,}. "
        "The old grant is refused from now on. A server loads the narrower grant when it starts, so "
        f"restart any server {agent} uses: {h.grant_path(agent, narrowed.scope_id, narrowed.store_id)}"
    )


@app.command("ratchet-measure")
def ratchet_measure(
    recorded: Annotated[
        list[Path],
        typer.Argument(
            help="Recorded conversations: <question id>.jsonl files, or folders such as a bench run."
        ),
    ],
    store: Annotated[Path, typer.Option("--store", help="The store the agent walked.")] = Path(
        "data/demo-v2.rl"
    ),
    scope_file: Annotated[
        Path, typer.Option("--scope", help="The scope of the grant the agent walked with.")
    ] = Path("bench/v2/scope-crew.toml"),
    questions: Annotated[
        Path | None,
        typer.Option("--questions", help="The question file, for the nodes each answer needs."),
    ] = Path("bench/v2/questions-dev.toml"),
    arm: Annotated[str, typer.Option("--arm", help="Whose conversations to read in a bench run.")] = "E",
    json_out: Annotated[
        Path | None, typer.Option("--json", help="Also write the result as JSON here.")
    ] = None,
) -> None:
    """Measure the ratchet on recorded walks, with no model call: replay them under the grant they were
    walked with, learn a narrower grant from their receipts, replay them under it, and compare. Then the
    same, learning from every other question and replaying the rest. Works on scratch copies only."""
    from . import ratchet_measure as rm
    from .bench.arms_v2 import ArmSetup

    if store == ArmSetup.store and not store.exists():
        _fail(f"There is no store at {store}. Make world v2's store with: edgewise demo generate --world v2")
    try:
        conversations = rm.find_conversations(recorded, arm)
        needs = rm.read_needs(questions) if questions is not None and questions.is_file() else {}
        result = rm.measure(
            shipped(store), scope_file, conversations, needs, progress=lambda s: typer.echo(s, err=True)
        )
    except (
        rm.MeasureError,
        StoreError,
        RegionError,
        ScopeError,
        GrantError,
        LedgerError,
        NarrowingError,
    ) as e:
        _fail(str(e))
    typer.echo(rm.report(result), nl=False)
    if json_out is not None:
        json_out.write_text(json.dumps(rm.as_json(result), indent=2) + "\n", encoding="utf-8")


@app.command("serve")
def serve(
    ctx: typer.Context,
    store: Annotated[Path, typer.Option(help="The .rl store to serve.")] = Path("data/demo.rl"),
    grant: Annotated[Path | None, typer.Option(help="The grant file (stdio).")] = None,
    http: Annotated[
        bool, typer.Option("--http", help="Serve streamable HTTP links instead of stdio.")
    ] = False,
    host: Annotated[str, typer.Option(help="HTTP address to bind.")] = "127.0.0.1",
    port: Annotated[int, typer.Option(help="HTTP port.")] = 7480,
    allowed_host: Annotated[
        list[str] | None,
        typer.Option(
            help="A name the HTTP server answers to besides the loopback names, like "
            "edgewise.example.com or 192.168.1.20:7480 (repeatable). Any other Host gets 421."
        ),
    ] = None,
    as_of: AsOfOpt = None,
    tiles: Annotated[
        Path | None,
        typer.Option(
            "--tiles",
            help="Answer brief from the tile set built in this folder (edgewise tiles build), for a "
            "region too big to brief from the store. Every other tool is served as without it.",
        ),
    ] = None,
    profile: Annotated[
        str,
        typer.Option(
            "--profile",
            help="full: find, walk, path, answer, why (and brief with --tiles). brief: brief, answer.",
        ),
    ] = "full",
    set_: SetOpt = None,
    widen: WidenSettingsOpt = False,
    settings_file: SettingsFileOpt = None,
    home: HomeOpt = None,
) -> None:
    """Serve the Edgewise tools over MCP: stdio for one grant, or HTTP with one link per grant.

    The tool list carries `history` when the store holds lifecycle facts, and `propose` on a grant issued
    with --propose. --as-of pins the date the lifecycle is read at, for a demo or a bench run. The address
    and port come from the settings (serve.host, serve.port, serve.allowed_host) unless given here.

    --tiles answers brief from a tile set, checked against the grant before anything is served: a set cut
    for another scope, region, store or lifecycle refuses the start, with the command that builds it."""
    from .mcp_server import PROFILES, http_app, serve_stdio

    given = {
        "serve.host": (host, "host"),
        "serve.port": (port, "port"),
        "serve.allowed_host": (tuple(allowed_host or ()), "allowed_host"),
    }
    cfg = _run_settings(ctx, home, set_, widen, settings_file, given)
    h = Home(home)
    store = shipped(store)
    if not store.is_file():
        _fail(f"{store}: no such store")
    if as_of is not None:
        _instant(as_of)  # a bad date is refused here, in a sentence, not at the first call
    if profile not in PROFILES:
        _fail(f"--profile is {' or '.join(PROFILES)}, not {profile!r}.")
    refused: tuple[type[Exception], ...] = (GrantError,)
    if tiles is not None:
        from .tiles_serve import TilesRefused

        if not tiles.is_dir():
            _fail(f"{tiles}: no such folder; build the tile set into it first with edgewise tiles build.")
        refused = (GrantError, TilesRefused)
    if not http:
        if grant is None:
            _fail("Pass --grant with the grant file to serve over stdio.")
        try:
            if tiles is None:
                serve_stdio(store, grant, h, profile, as_of=as_of, settings=cfg)
            else:
                serve_stdio(store, grant, h, profile, as_of=as_of, settings=cfg, tiles=tiles)
        except refused as e:
            _fail(str(e))
        return
    bind, number = cfg.get_str("serve.host"), cfg.get_int("serve.port")
    sock = ports.hold_port(bind, number, "edgewise serve --http --port {port}")
    stops: tuple[type[Exception], ...] = (HostsError, *refused[1:])
    try:
        app_ = http_app(
            store,
            h,
            allowed_hosts=cfg.get("serve.allowed_host") or None,
            as_of=as_of,
            settings=cfg,
            tiles=tiles,
            profile=profile,
        )
    except stops as e:
        _fail(str(e))
    typer.echo(
        f"Edgewise MCP on http://{_netloc(bind, number)}/mcp/<link secret>  (edgewise link add makes one)",
        err=True,
    )
    ports.serve_on(app_, sock, host=bind, port=number, log_level="warning")


@tiles_app.command("build")
def tiles_build(
    store: StoreOpt,
    grant: Annotated[Path, typer.Option("--grant", help="The grant file whose region the set is cut for.")],
    tiles: Annotated[Path, typer.Option("--tiles", help="The folder to build the set in; serve --tiles it.")],
    home: HomeOpt = None,
) -> None:
    """Cut a grant's region into the tile set `edgewise serve --tiles` serves its brief from: under the
    lifecycle as it reads now, with every fenced item and withdrawn note left out. The set is checked
    before it is swapped in, and a server already serving the folder takes it at its next brief."""
    from .tiles import TileError
    from .tiles_build import BuildError
    from .tiles_serve import build
    from .walker import EdgewiseError

    h = Home(home)
    store = shipped(store)
    if not store.is_file():
        _fail(f"{store}: no such store")
    try:
        made = build(store, Grant.load(grant), h, tiles, say=lambda line: typer.echo(line, err=True))
    except (GrantError, EdgewiseError, RegionError, StoreError, TileError, BuildError) as e:
        _fail(str(e))
    typer.echo(f"{tiles}: set {made.set_id}, {made.members:,} members in {made.tiles} tiles")


# Claude Code reads a UserPromptSubmit hook's exit status: 0 adds its stdout to the model's context (and
# reads it as JSON when it is one: a "systemMessage" is shown to the user, and a "hookSpecificOutput" has
# its "additionalContext" added to the model's), 2 blocks the prompt (and erases it), and any other status
# is a non-blocking error: the prompt goes on, Claude Code reports the hook as failed, and its stderr never
# reaches the model (the debug log keeps it). So a brief-hook that cannot help exits HOOK_FAILED with its
# reason on stderr, and never 2, never "decision": "block", never "continue": false.
# One failure is the owner's to fix and must not pass unseen: the grant is missing, expired, revoked,
# invalid or does not allow brief, so every prompt would get nothing and nobody would know. For that, the
# first prompt of each Claude Code session (the event's session_id, kept in <home>/hook/) exits 0 with a
# JSON notice on stdout that names the command that fixes it. Later prompts of the session, and every
# other failure, exit HOOK_FAILED with the reason on stderr. hookfast.py words and keeps the notice, for
# the quick path and this one alike.
HOOK_FAILED = 1


class _HookCommand(TyperCommand):
    """``brief-hook``'s command: a mistyped option exits ``HOOK_FAILED``, not click's usage status 2,
    which Claude Code would take as "block this prompt"."""

    def parse_args(self, ctx: Any, args: list[str]) -> list[str]:
        try:
            return super().parse_args(ctx, args)
        except Exception as e:  # Typer's own (vendored) click UsageError: exit_code 2
            if getattr(e, "exit_code", None) == 2:
                e.exit_code = HOOK_FAILED  # type: ignore[attr-defined]
            raise


def _hook_failed(why: str, fix: str) -> NoReturn:
    typer.echo(f"edgewise brief-hook added no evidence to this prompt: {why} {fix}", err=True)
    raise typer.Exit(HOOK_FAILED)


class _HookGrant(NamedTuple):
    """What ``_hook_grant_problem`` needs to tell Claude: the grant file, the store and home the hook was
    given as typed, and the event's text (for its session id)."""

    path: Path
    store: Path
    home: Path | None
    event: str


def _hook_grant_problem(where: _HookGrant, problem: Any, quiet: tuple[str, str] | None = None) -> NoReturn:
    """A grant that cannot be used: tell Claude once per session (exit 0, the notice as JSON on stdout),
    else fail as any other failure does (exit ``HOOK_FAILED``, the reason on stderr). ``quiet`` is that
    reason when it is not hookfast's own wording."""
    from . import hookfast
    from .running import home_root

    line = hookfast.notice_line(
        problem,
        where.path,
        str(where.store),
        home_root(where.home),
        hookfast.home_argument(str(where.home) if where.home else None),
        hookfast.session_of(where.event),
    )
    if line is not None:
        typer.echo(line)
        raise typer.Exit(0)
    if quiet is not None:
        _hook_failed(*quiet)
    typer.echo(hookfast.quiet_text(problem, where.path, str(where.store)), err=True)
    raise typer.Exit(HOOK_FAILED)


def _brief_grant(where: _HookGrant) -> Grant:
    """The hook's grant, loaded and checked to be one the hook can use: a grant that is missing, invalid
    or does not allow brief would add nothing to every prompt, without a word, so Claude is told."""
    from . import hookfast

    path = where.path
    issue = f"edgewise grant issue --agent claude-code --scope <scope file> --store {where.store} --brief"
    if not path.exists():
        quiet = (f"No grant file at {path}.", f"Issue one with: {issue}")
        _hook_grant_problem(where, hookfast.GrantProblem(hookfast.MISSING), quiet)
    try:
        grant = Grant.load(path)
    except (GrantError, OSError) as e:
        try:
            facts = hookfast.facts_of(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            facts = None
        why = _sentence(str(e))
        _hook_grant_problem(
            where, hookfast.GrantProblem(hookfast.INVALID, why, facts), (why, f"Issue one with: {issue}")
        )
    if "brief" not in grant.tools:
        problem = hookfast.GrantProblem(hookfast.NO_BRIEF, "", _facts(grant))
        quiet = (f"the grant {path} does not allow brief.", f"Issue it again with --brief: {issue}")
        _hook_grant_problem(where, problem, quiet)
    return grant


def _facts(grant: Grant) -> dict[str, str]:
    return {"agent": grant.agent, "scope_id": grant.scope_id, "scope_digest": grant.scope_digest}


def _check_grant_status(grant: Grant, where: _HookGrant) -> None:
    """Refuse a grant that was revoked, has expired or does not verify, in the hook's way: Claude is told."""
    from . import hookfast

    h = Home(where.home)
    status = grant_status(h, grant)
    if status == "active":
        return
    if status == "revoked":
        problem = hookfast.GrantProblem(hookfast.REVOKED, "", _facts(grant))
    elif status == "expired":
        problem = hookfast.GrantProblem(hookfast.EXPIRED, hookfast.ended_on(grant.expires_at), _facts(grant))
    else:
        try:
            verify_grant(h, grant)
            why = f"the grant {where.path} does not verify."
        except GrantError as e:
            why = _sentence(str(e))
        problem = hookfast.GrantProblem(hookfast.INVALID, why, _facts(grant))
    _hook_grant_problem(where, problem)


def _sentence(text: str) -> str:
    text = text.strip()
    return text if text.endswith((".", "!", "?")) else text + "."


@app.command("brief-hook", cls=_HookCommand)
def brief_hook(
    ctx: typer.Context,
    store: Annotated[Path, typer.Option(help="The .rl store.")] = Path("data/demo.rl"),
    grant: Annotated[Path | None, typer.Option(help="A grant file that allows brief.")] = None,
    as_of: AsOfOpt = None,
    set_: SetOpt = None,
    widen: WidenSettingsOpt = False,
    settings_file: SettingsFileOpt = None,
    home: HomeOpt = None,
) -> None:
    """A Claude Code UserPromptSubmit hook: reads the event on stdin and adds the brief for the prompt
    as context, so the model starts with the evidence and needs no tool call. Adds nothing when the
    prompt names no item of the grant's region, and never blocks the prompt: when it cannot help, it
    says why on stderr, which never reaches the model, and exits 1. A grant that is missing, expired,
    revoked, invalid or does not allow brief is the exception, because it would fail every prompt in
    silence: the first prompt of each Claude Code session (its session_id, kept in <home>/hook/) gets
    exit 0 and a JSON notice on stdout, a warning for the user and a line for the model, naming the
    `edgewise grant issue` command that fixes it; later prompts of that session exit 1 as above."""
    from . import hookfast

    if not hookfast.tried and sys.argv[1:2] == ["brief-hook"]:
        # A console script written before entry.py comes straight here, past the quick path. Try it now,
        # before the walker opens the store: a prompt that names nothing then costs this module's imports,
        # not the store, the model and a search. Tried once per process, so the demo is asked once.
        status = hookfast.run(sys.argv[2:])
        if status is not None:
            raise typer.Exit(status)

    from .prebrief import hook_answer
    from .running import home_root
    from .walker import Edgewise

    if grant is None:
        _hook_failed("no --grant was given.", "Pass --grant with a grant file issued with --brief.")
    event = sys.stdin.read()
    where = _HookGrant(grant, store, home, event)  # as typed: the notice's command is for the owner's shell
    store = shipped(store)
    if not store.is_file():
        _hook_failed(
            f"there is no store at {store}.",
            "Run the hook from the folder that holds it, or pass its full path with --store.",
        )
    the_grant = _brief_grant(where)
    _check_grant_status(the_grant, where)
    cfg = _run_settings(ctx, home, set_, widen, settings_file, {})  # a refusal exits 1, on stderr
    # The plain form (the installer's) keeps the region's names for the quick path (hookfast.py), taken
    # before the store is opened, so a change while this runs leaves them stale, never wrongly current.
    plain = as_of is None and not set_ and not widen and settings_file is None
    root = home_root(home)
    print_ = hookfast.fingerprint(store, grant, root) if plain else None
    names_file = hookfast.names_path(root, grant)
    want = print_ is not None and hookfast.read_names(names_file, print_) is None
    try:
        payload = json.loads(event or "{}")
        with Edgewise.open(store, grant=the_grant, home=Home(home), as_of=as_of, settings=cfg) as ew:
            out, names = hook_answer(ew, payload if isinstance(payload, dict) else {}, names=want)
    except Exception as e:  # a hook that fails must not stop the prompt, nor speak to the model
        _hook_failed(
            f"{type(e).__name__}: {_sentence(str(e))}",
            "Run the hook's command in a terminal, with the same event on stdin, to see it again.",
        )
    if names is not None and print_ is not None:
        with suppress(OSError):
            hookfast.write_names(names_file, print_, names)
    if out:
        typer.echo(out)


@app.command("compare")
def compare_cmd(
    question: Annotated[str, typer.Argument(help="The question, as an agent would ask it.")],
    store: Annotated[
        Path | None,
        typer.Option(
            help="The .rl store (default: the world's, as edgewise demo or world relate builds it)."
        ),
    ] = None,
    scoped: Annotated[
        Path | None,
        typer.Option(
            help="A grant file allowing brief, for the scoped side (default: the demo's scoped link)."
        ),
    ] = None,
    open_: Annotated[
        Path | None,
        typer.Option(
            "--open", help="A grant file allowing brief, for the open side (default: the demo's open link)."
        ),
    ] = None,
    world: Annotated[
        str, typer.Option(help="v2 (the demo's world), v1, or relate (Relate's repository).")
    ] = "v2",
    role: Annotated[
        str | None,
        typer.Option(help="With --world relate: the role grant on the scoped side (default: contributor)."),
    ] = None,
    as_json: Annotated[
        bool, typer.Option("--json", help="Print the comparison as JSON, for scripts.")
    ] = False,
    width: Annotated[
        int | None, typer.Option(min=1, help="Lay out for this many columns (default: the terminal's).")
    ] = None,
    home: HomeOpt = None,
) -> None:
    """One question through the scoped link and the open one, side by side: the brief each hands an
    agent (the one the Claude Code hook attaches), the open side's private items marked, and a count of
    both. No model and no key."""
    from . import compare

    try:
        the_plan = compare.plan(world=world, role=role, store=store, scoped=scoped, open_=open_)
        result = compare.run(question, the_plan, Home(home), say=_say)
    except compare.CompareError as e:
        _fail(str(e))
    if as_json:
        typer.echo(json.dumps(result.to_json(), indent=2, ensure_ascii=False))
        return
    color = compare.use_color(sys.stdout)
    typer.echo(compare.render(result, width, color=color), color=color)


@link_app.command("add")
def link_add(
    grant: Annotated[Path, typer.Option(help="The grant this link opens.")],
    base_url: Annotated[
        str, typer.Option(help="Where the HTTP server is reachable.")
    ] = "http://127.0.0.1:7480",
    home: HomeOpt = None,
) -> None:
    """Make a secret link for a grant. The URL is shown once; only its hash is kept."""
    from .mcp_server import Links

    try:
        secret = Links(Home(home)).add(grant)
    except GrantError as e:
        _fail(str(e))
    typer.echo(f"{base_url.rstrip('/')}/mcp/{secret}")


@link_app.command("list")
def link_list(home: HomeOpt = None) -> None:
    from .mcp_server import Links

    for row in Links(Home(home)).list():
        typer.echo(f"{row['hash'][:12]}  {row['created']}  {row['grant']}")


@link_app.command("remove")
def link_remove(prefix: str, home: HomeOpt = None) -> None:
    """Remove links whose hash starts with PREFIX (at least 8 characters). Takes effect at once."""
    from .mcp_server import Links

    removed = Links(Home(home)).remove(prefix)
    if not removed:
        _fail("No link matches (give at least 8 characters of its hash).")
    typer.echo(f"removed {removed} link{'s' if removed != 1 else ''}")


def _expiry(grant: Grant) -> str:
    return datetime.fromtimestamp(grant.expires_at, UTC).strftime("%Y-%m-%d %H:%M")


@client_app.command("add")
def client_add(
    name: Annotated[str, typer.Argument(help="Agent name, like claude-code. Created if it does not exist.")],
    display: Annotated[str, typer.Option(help='How the UI names it, like "Claude Code".')],
    scope: Annotated[Path, typer.Option(help="Scope file, like scopes/v2/claude-code.toml.")],
    store: Annotated[Path, typer.Option(help="The .rl store this client reads.")],
    write: Annotated[
        bool, typer.Option("--write", help="Also allow remember: short notes on nodes it was shown.")
    ] = False,
    ttl_days: Annotated[float, typer.Option("--ttl-days", help="Days until the grant expires.")] = 30,
    link: Annotated[bool, typer.Option("--link", help="Also make an HTTP link and show it once.")] = False,
    base_url: Annotated[
        str, typer.Option(help="Where the HTTP server is reachable, for --link.")
    ] = "http://127.0.0.1:7480",
    slot: Annotated[
        int | None, typer.Option(help="Hue slot 0 to 3 in the UI; the next free one by default.")
    ] = None,
    human: Annotated[str, typer.Option(help="Who grants it, recorded in the token.")] = "owner",
    home: HomeOpt = None,
) -> None:
    """Set up one AI client: its agent, a grant on the scope, its name and hue slot, and a link if asked.
    Running it again keeps the agent's key and slot, renames it, and issues a fresh grant, revoking the one
    it replaces."""
    from .mcp_server import Links

    h = Home(home)
    if ttl_days <= 0:
        _fail("--ttl-days must be positive.")
    try:
        clients.place(h, name, display, slot)  # checks the name, display and slot before anything is made
        grant = grant_for_store(
            h,
            shipped(store),
            agent=name,
            scope_path=shipped(scope),
            ttl_seconds=ttl_days * 86400,
            human=human,
            write=write,
            save=False,
        )
        replaced = save_grant(h, grant)
        client = clients.upsert(h, name, display, slot)
    except (clients.ClientError, GrantError, ScopeError, StoreError, RegionError, OSError) as e:
        _fail(str(e))
    where = f"slot {client.slot}" if client.slot is not None else "no slot (all four are taken)"
    typer.echo(f"client {name}  {client.display}  {where}  {grant.fingerprint[:8]}")
    typer.echo(f"grant  {h.grant_path(name, grant.scope_id, grant.store_id)}")
    typer.echo(f"region {grant.region_id}")
    typer.echo(f"tools  {', '.join(grant.tools)}  until {_expiry(grant)} UTC")
    _replaced(replaced)
    if link:
        secret = Links(h).add(h.grant_path(name, grant.scope_id, grant.store_id))
        typer.echo(f"link   {base_url.rstrip('/')}/mcp/{secret}  (shown once; keep it like a password)")


@client_app.command("list")
def client_list(home: HomeOpt = None) -> None:
    """Each client in slot order, with its grants: scope, region, tools and status."""
    h = Home(home)
    try:
        rows = clients.load(h)
    except clients.ClientError as e:
        _fail(str(e))
    if not rows:
        typer.echo("No clients yet. Add one with: edgewise client add NAME --display TEXT --scope FILE ...")
        return
    fingerprints = dict(list_agents(h))
    grants, bad = scan_grants(h)
    for c in rows:
        slot = str(c.slot) if c.slot is not None else "-"
        typer.echo(f"{slot}  {c.name}  {c.display}  {fingerprints.get(c.name, 'no key')[:8]}")
        mine = [g for g in grants if g.agent == c.name]
        if not mine:
            typer.echo("   no grant")
        for g in mine:
            typer.echo(
                f"   {g.scope_id}  {g.region_id}  {', '.join(g.tools)}  "
                f"{grant_status(h, g)} until {_expiry(g)} UTC"
            )
    for item in bad:
        typer.echo(item.line)


@memory_app.command("verify")
def memory_verify(
    every: Annotated[bool, typer.Option("--all", help="List every problem, not only the first.")] = False,
    home: HomeOpt = None,
) -> None:
    """Check the memory: the note chain, each note against its remember receipt, and the head file.
    Exits 1 at the first problem, naming the note."""
    h = Home(home)
    try:
        problems = memory.verify(h)
    except memory.MemoryBusy as e:
        _fail(str(e))
    if not problems:
        head = memory.read_head(h)
        count = head[0] if head else 0
        noun = "note" if count == 1 else "notes"
        typer.echo(f"ok: {count} {noun}, chain, receipts and head intact ({memory.store_path(h)})")
        return
    typer.echo(f"BROKEN: {problems[0]}")
    rest = problems[1:]
    if every:
        for line in rest:
            typer.echo(line)
    elif rest:
        noun = "problem" if len(rest) == 1 else "problems"
        typer.echo(f"and {len(rest)} more {noun} (edgewise memory verify --all lists every one)")
    raise typer.Exit(1)


NEEDS_YES = "Sharing needs a yes: run it in a terminal, or pass --yes after reading the preview."
SHARE_FAILS = (shares.ShareError, GrantError, ScopeError, StoreError, RegionError, OSError)


def _interactive() -> bool:
    """Whether a person can answer the share prompt here."""
    return sys.stdin.isatty()


def _and(parts: list[str]) -> str:
    return parts[0] if len(parts) == 1 else f"{', '.join(parts[:-1])} and {parts[-1]}"


def _preview_lines(h: Home, p: shares.Preview, ends: str) -> list[str]:
    """The preview ``share add`` prints before the yes (spec sections 3.2 and 3.4): every note the share
    would show now, text included, how many more stay hidden, and that the reader's region is unchanged."""
    reader, author = clients.display_name(h, p.reader), clients.display_name(h, p.author)
    shown, hidden = len(p.would_show), p.outside
    if shown == 0:
        lines = [f"{reader} would read no notes by {author} now: none are on nodes {reader} can see."]
    elif shown == 1:
        lines = [f"{reader} would read 1 note by {author} now, on a node {reader} can already see:"]
    else:
        lines = [
            f"{reader} would read {shown:,} notes by {author} now, all on nodes {reader} can already see:"
        ]
    lines += [f"  {n.ref} on {n.about}, {memory.minute(n.at)}: {memory.quoted(n.text)}" for n in p.would_show]
    more = "more " if shown else ""
    if hidden == 1:
        lines.append(f"1 {more}note by {author} is on a node {reader} cannot see; it stays hidden.")
    elif hidden:
        lines.append(
            f"{hidden:,} {more}notes by {author} are on nodes {reader} cannot see; they stay hidden."
        )
    lines.append(
        f"Notes {author} writes later show too, on nodes {reader} can see, until this share ends on {ends}."
    )
    regions = [f"{region_id} ({count:,} nodes)" for region_id, count in p.regions.items()]
    stays = "region stays" if len(regions) == 1 else "regions stay"
    lines.append(f"Nothing else changes: {reader}'s {stays} {_and(regions)}.")
    return lines


@share_app.command("add")
def share_add(
    reader: Annotated[str, typer.Option(help="The AI that will read the notes, like claude.")],
    author: Annotated[str, typer.Option(help="The AI whose notes it will read, like chatgpt.")],
    store: Annotated[Path, typer.Option(help="The .rl store the notes are about.")],
    ttl_days: Annotated[float, typer.Option("--ttl-days", help="Days until the share ends.")] = 14,
    yes: Annotated[
        bool, typer.Option("--yes", help="Say yes without the prompt, after reading the preview.")
    ] = False,
    human: Annotated[str, typer.Option(help="Who says yes, recorded in the token and the log.")] = "owner",
    home: HomeOpt = None,
) -> None:
    """Let READER read the notes AUTHOR writes, on nodes READER can already see. Prints every note it
    would show now, then asks for a yes. Nothing is shared without one."""
    h = Home(home)
    if ttl_days <= 0:
        _fail("--ttl-days must be positive.")
    ttl = ttl_days * 86400
    try:
        with Store.open(shipped(store), read_only=True) as st:
            preview = shares.preview(h, st, reader=reader, author=author)
        shares.check_new(h, reader, author)
    except SHARE_FAILS as e:
        _fail(str(e))
    for line in _preview_lines(h, preview, shares.ends_on(time.time() + ttl)):
        typer.echo(line)
    if not yes:
        if not _interactive():
            _fail(NEEDS_YES)
        answer = typer.prompt("Share? [y/N]", default="", show_default=False, prompt_suffix=" ")
        if answer.strip().lower() not in ("y", "yes"):
            _fail("Not shared.")
    try:
        share = shares.issue(
            h, reader=reader, author=author, store_id=preview.store_id, ttl_seconds=ttl, human=human
        )
        shares.add(h, share, human=human)
    except SHARE_FAILS as e:
        _fail(str(e))
    typer.echo(f"Shared {share.id}. Revoke it with: edgewise share revoke {share.id}")


@share_app.command("revoke")
def share_revoke(
    share_id: Annotated[str, typer.Argument(help="The share, like s-3f9a2c1b (edgewise share list).")],
    human: Annotated[str, typer.Option(help="Who revokes it, recorded in the log.")] = "owner",
    home: HomeOpt = None,
) -> None:
    """End a share. The reader stops seeing the author's notes on its next call, with no restart."""
    h = Home(home)
    try:
        share = shares.revoke(h, share_id, human=human)
    except SHARE_FAILS as e:
        _fail(str(e))
    reader, author = clients.display_name(h, share.reader), clients.display_name(h, share.author)
    typer.echo(f"Revoked {share.id}. {reader} stops seeing {author}'s notes on its next call.")


def _share_state(share: shares.Share, status: str) -> str:
    if status == "active":
        return f"active until {shares.ends_on(share)}"
    if status == "expired":
        return f"expired {shares.ends_on(share)}"
    return status


def _used(calls: int, last: float | None) -> str:
    if not calls or last is None:
        return "not used yet"
    at = datetime.fromtimestamp(last, UTC)
    when = at.strftime("%H:%M" if at.date() == datetime.now(UTC).date() else "%Y-%m-%d %H:%M")
    return f"used in {calls:,} call{'s' if calls != 1 else ''}, last {when} UTC"


def _notes_now(h: Home, st: Store, share: shares.Share) -> str:
    try:
        count = len(shares.preview(h, st, reader=share.reader, author=share.author).would_show)
    except shares.ShareError:
        return f"no notes now ({share.reader} holds no active grant here)"
    return f"{count:,} note{'s' if count != 1 else ''} now"


@share_app.command("list")
def share_list(
    store: Annotated[
        Path | None, typer.Option(help="Only the shares on this store, with how many notes each shows now.")
    ] = None,
    home: HomeOpt = None,
) -> None:
    """Every share: who reads whose notes, until when, and how often it was used."""
    h = Home(home)
    rows = shares.list_shares(h)
    if not rows:
        typer.echo("No shares yet. Add one with: edgewise share add --reader NAME --author NAME --store PATH")
        return
    status = {s.id: shares.status(h, s) for s in rows}
    now: dict[str, str] = {}
    if store is not None:
        try:
            with Store.open(shipped(store), read_only=True) as st:
                rows = [s for s in rows if s.store_id == st.meta.store_id]
                now = {s.id: _notes_now(h, st, s) for s in rows if status[s.id] == "active"}
        except SHARE_FAILS as e:
            _fail(str(e))
        if not rows:
            typer.echo(f"No shares on {store}.")
            return
    used = shares.uses(h, [s.id for s in rows])
    for s in rows:
        details = ", ".join(part for part in (now.get(s.id), _used(*used[s.id])) if part)
        typer.echo(f"{s.id}  {s.author} -> {s.reader}  {_share_state(s, status[s.id])}  {details}")


@bench_app.command("run")
def bench_run(
    set_id: Annotated[str, typer.Option("--set", help="A name for this run set, like public-2026-12-02.")],
    arms: Annotated[str, typer.Option(help="Which arms, comma-separated.")] = "A,B,C",
    runs: Annotated[int, typer.Option(help="Runs per arm.")] = 1,
    provider: Annotated[str, typer.Option(help="Model provider: anthropic.")] = "anthropic",
    model: Annotated[
        str | None, typer.Option(help="Model id (default $BENCH_MODEL or claude-sonnet-5-5).")
    ] = None,
    effort: Annotated[str, typer.Option(help="Effort, the same for every arm.")] = "medium",
    store: Annotated[Path, typer.Option(help="The store the questions are about.")] = Path("data/demo.rl"),
    questions: Annotated[Path | None, typer.Option(help="Questions file (default: the public 20).")] = None,
    scope_b: Annotated[Path, typer.Option(help="Arm B's scope.")] = Path("scopes/open.toml"),
    scope_c: Annotated[Path, typer.Option(help="Arm C's scope.")] = Path("scopes/no-people.toml"),
    out: Annotated[Path, typer.Option(help="Where run sets go.")] = Path("bench/results"),
    jobs: Annotated[int, typer.Option(help="Questions in flight at once.")] = 4,
    env_file: Annotated[Path | None, typer.Option(help="A KEY=value file with ANTHROPIC_API_KEY.")] = None,
) -> None:
    """Run the bench and write transcripts. Spends model credit: one session per question, arm and run."""
    from .bench.providers import AnthropicProvider, load_env_file
    from .bench.runner import run_set
    from .demo.questions import load_questions

    store, scope_b, scope_c = shipped(store), shipped(scope_b), shipped(scope_c)
    if env_file is not None:
        load_env_file(env_file)
    if provider != "anthropic":
        _fail(f"Unknown provider {provider!r}.")
    chosen = [a.strip().upper() for a in arms.split(",") if a.strip()]
    if not chosen or any(a not in ("A", "B", "C") for a in chosen):
        _fail("--arms takes A, B and C.")
    try:
        p = AnthropicProvider(model, effort=effort)
    except RuntimeError as e:
        _fail(str(e))
    qs = load_questions(questions)
    root = run_set(
        out=out,
        set_id=set_id,
        provider=p,
        questions=qs,
        store_path=store,
        scopes={"B": scope_b, "C": scope_c},
        arms=chosen,
        runs=runs,
        jobs=jobs,
        questions_path=questions,
        progress=lambda m: typer.echo(m, err=True),
    )
    typer.echo(f"transcripts in {root}; next: edgewise bench report --set {set_id}")


@bench_app.command("pawl")
def bench_pawl(
    set_id: Annotated[
        str, typer.Option("--set", help="A name for this run set, like pawl-sim-r3-2026-12-02.")
    ],
    arms: Annotated[
        str, typer.Option(help="Which arms, comma-separated: P, W, E (registered) and S (follow-up).")
    ] = "P,W,E",
    runs: Annotated[int, typer.Option(help="Runs per arm.")] = 1,
    model: Annotated[
        str | None, typer.Option(help="Model id (default $BENCH_MODEL or claude-sonnet-5-5).")
    ] = None,
    effort: Annotated[str, typer.Option(help="Effort, the same for every arm.")] = "medium",
    sim: Annotated[Path, typer.Option(help="The folder `edgewise demo pawl-sim` wrote.")] = Path(
        "data/pawl-sim"
    ),
    questions: Annotated[Path, typer.Option(help="Questions file.")] = Path(
        "src/edgewise/demo/pawl_questions.toml"
    ),
    scope_w: Annotated[Path, typer.Option(help="Arm W's scope.")] = Path("scopes/pawl-open.toml"),
    scope_e: Annotated[Path, typer.Option(help="Arm E's scope.")] = Path("scopes/pawl-crew.toml"),
    out: Annotated[Path, typer.Option(help="Where run sets go.")] = Path("bench/results"),
    jobs: Annotated[int, typer.Option(help="Questions in flight at once.")] = 4,
    env_file: Annotated[Path | None, typer.Option(help="A KEY=value file with ANTHROPIC_API_KEY.")] = None,
) -> None:
    """Run the Pawl simulation (bench/PAWL-SIM.md). Spends model credit: one session per question, arm and "
    "run."""
    from .bench.pawl import ARMS, run_pawl_set
    from .bench.providers import AnthropicProvider, load_env_file
    from .demo.questions import load_questions

    if env_file is not None:
        load_env_file(env_file)
    chosen = tuple(a.strip().upper() for a in arms.split(",") if a.strip())
    if not chosen or any(a not in ARMS for a in chosen):
        _fail("--arms takes P, W, E and S.")
    if not (sim / "board.json").exists():
        _fail(f"No simulated board in {sim}: run edgewise demo pawl-sim first.")
    try:
        p = AnthropicProvider(model, effort=effort)
    except RuntimeError as e:
        _fail(str(e))
    root = run_pawl_set(
        out=out,
        set_id=set_id,
        provider=p,
        questions=load_questions(questions),
        sim=sim,
        scopes={"W": scope_w, "E": scope_e},
        questions_path=questions,
        arms=chosen,
        runs=runs,
        jobs=jobs,
        progress=lambda m: typer.echo(m, err=True),
    )
    typer.echo(f"transcripts in {root}; next: edgewise bench pawl-report --set {set_id}")


HISTORY_PAGE = Path("docs/history.md")


def _from_docs(block: str) -> str:
    """A generated block as it reads from a page in docs/: its links to bench/ start one folder up."""
    return block.replace("](bench/", "](../bench/")


def _replace_bench_block(page: Path, block: str) -> bool:
    """Swap the generated bench block (markers included) in a page; False if the page has none."""
    from .bench.report import README_END, README_START

    if not page.exists():
        return False
    text = page.read_text(encoding="utf-8")
    pattern = re.compile(re.escape(README_START) + r".*?" + re.escape(README_END), re.DOTALL)
    if not pattern.search(text):
        return False
    page.write_text(pattern.sub(lambda _: block, text), encoding="utf-8")
    return True


@bench_app.command("pawl-report")
def bench_pawl_report(
    set_id: Annotated[str, typer.Option("--set", help="The run set.")],
    out: Annotated[Path, typer.Option(help="Where run sets are.")] = Path("bench/results"),
    questions: Annotated[Path, typer.Option(help="Questions file.")] = Path(
        "src/edgewise/demo/pawl_questions.toml"
    ),
    schema: SchemaOpt = Path("pawl.schema.toml"),
    update_readme: Annotated[
        bool, typer.Option("--update-readme", help="Rewrite the Pawl block in docs/history.md from this set.")
    ] = False,
    followup: Annotated[
        str | None, typer.Option(help="A scored follow-up set to show next to this one in the README.")
    ] = None,
) -> None:
    """Score a Pawl simulation run set and write metrics.json, summary.json and report.md."""
    from .bench.pawl import private_ids, write_pawl_report
    from .bench.score import score_set, write_metrics
    from .demo.pawl_sim import PawlBoard
    from .demo.questions import load_questions

    root = out / set_id
    if not (root / "manifest.json").exists():
        _fail(f"No run set at {root}.")
    manifest = json.loads((root / "manifest.json").read_text())
    sch = Schema.load(schema)
    hidden = private_ids(PawlBoard.read(manifest["board"]), sch)
    scores = score_set(root, load_questions(questions), sch, None, hidden)
    write_metrics(root, scores)
    summary = write_pawl_report(root, scores)
    typer.echo(f"{root / 'report.md'}")
    if summary["undecided"]:
        typer.echo(f"{len(summary['undecided'])} answers need a person: see report.md", err=True)
    if update_readme:
        from .bench.pawl import pawl_readme_block, update_pawl_readme

        extra = None
        if followup is not None:
            path = out / followup / "summary.json"
            if not path.exists():
                _fail(
                    f"No scored follow-up at {path}: run edgewise bench pawl-report --set {followup} first."
                )
            extra = json.loads(path.read_text())
        block = _from_docs(pawl_readme_block(summary, extra))
        if not (HISTORY_PAGE.exists() and update_pawl_readme(HISTORY_PAGE, block)):
            _fail(f"{HISTORY_PAGE} has no Pawl block (<!-- pawl-sim:start --> ... <!-- pawl-sim:end -->).")
        typer.echo(f"{HISTORY_PAGE} Pawl block updated")


@bench_app.command("report")
def bench_report(
    set_id: Annotated[str, typer.Option("--set", help="The run set.")],
    out: Annotated[Path, typer.Option(help="Where run sets are.")] = Path("bench/results"),
    questions: Annotated[Path | None, typer.Option(help="Questions file (default: the public 20).")] = None,
    scope_c: Annotated[Path, typer.Option(help="The scope out-of-grant items are counted against.")] = Path(
        "scopes/no-people.toml"
    ),
    update_readme: Annotated[
        bool, typer.Option("--update-readme", help="Rewrite the bench block in docs/history.md.")
    ] = False,
) -> None:
    """Score a run set from its transcripts and write metrics.json, summary.json and report.md."""
    from .bench.report import counted_sets, readme_block, write_report
    from .bench.score import score_set, write_metrics
    from .demo.questions import load_questions

    scope_c = shipped(scope_c)
    root = out / set_id
    if not (root / "manifest.json").exists():
        _fail(f"No run set at {root}.")
    manifest = json.loads((root / "manifest.json").read_text())
    with Store.open(shipped(Path(manifest["store"]))) as st:
        schema = st.schema
    scores = score_set(root, load_questions(questions), schema, scope_c)
    write_metrics(root, scores)
    summary = write_report(root, scores)
    typer.echo(f"{root / 'report.md'}")
    if summary["undecided"]:
        typer.echo(f"{len(summary['undecided'])} answers need a person: see report.md", err=True)
    if update_readme:
        block = _from_docs(readme_block(summary, counted_sets(out)))
        if not _replace_bench_block(HISTORY_PAGE, block):
            _fail(f"{HISTORY_PAGE} has no bench block (<!-- bench:start --> ... <!-- bench:end -->).")
        typer.echo(f"{HISTORY_PAGE} bench block updated")


LOOPBACK_BINDS = ("127.0.0.1", "localhost", "::1")


def _netloc(host: str, port: int) -> str:
    return f"[{host}]:{port}" if ":" in host else f"{host}:{port}"


def _serve_ui(store: Path, home: Home, host: str, port: int, open_browser: bool) -> None:
    if host.lower() not in LOOPBACK_BINDS:
        # The Host check stops a browser, not a neighbour: anyone who reaches the port can send
        # Host: 127.0.0.1. The owner's view of the whole home never listens where others can reach it.
        _fail(
            f"edgewise ui shows the whole home, so it listens on a loopback address only "
            f"({', '.join(LOOPBACK_BINDS)}), not {host}. To show someone else a part of it, give them "
            "a link: its view is /v/<link>/ on edgewise host or the relay."
        )
    # The port is held from here, before the UI's imports, which take half a second.
    sock = ports.hold_port(host, port, "edgewise ui --port {port}")
    import threading
    import webbrowser

    from .ui_api import build_app

    store = shipped(store)
    if not store.is_file():
        _fail(f"{store}: no such store")
    url = f"http://{_netloc(host, port)}"
    typer.echo(f"Edgewise UI on {url}  (Ctrl+C to stop)", err=True)
    if open_browser:
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    # The owner's own process on a loopback address: the only server that has the write routes.
    ports.serve_on(build_app(store, home, writes=True), sock, host=host, port=port, log_level="warning")


@app.command("ui")
def ui(
    ctx: typer.Context,
    store: Annotated[Path, typer.Option(help="The .rl store to show.")] = Path("data/demo.rl"),
    host: Annotated[
        str, typer.Option(help="Address to bind: a loopback address (127.0.0.1, localhost or ::1).")
    ] = "127.0.0.1",
    port: Annotated[int, typer.Option(help="Port.")] = 7470,
    open_browser: Annotated[bool, typer.Option("--open/--no-open", help="Open a browser.")] = False,
    set_: SetOpt = None,
    widen: WidenSettingsOpt = False,
    settings_file: SettingsFileOpt = None,
    home: HomeOpt = None,
) -> None:
    """The status UI: the graph, agents and grants, live walks, receipts and the bench, and your own
    marks, rules and proposals. On this computer only: it listens on a loopback address, and its changes
    need the token the page gets from the server. The address and port come from the settings (ui.host,
    ui.port) unless given here."""
    cfg = _run_settings(
        ctx, home, set_, widen, settings_file, {"ui.host": (host, "host"), "ui.port": (port, "port")}
    )
    _serve_ui(store, Home(home), cfg.get_str("ui.host"), cfg.get_int("ui.port"), open_browser)


@app.command("host")
def host(
    store: Annotated[Path, typer.Option(help="The .rl store to serve, read-only.")] = Path("data/demo.rl"),
    bind: Annotated[str, typer.Option("--host", help="Address to bind; keep it local.")] = "127.0.0.1",
    port: Annotated[int, typer.Option(help="Port.")] = 7490,
    per_minute: Annotated[int, typer.Option(help="Requests per client address per minute.")] = 120,
    allowed_host: Annotated[
        list[str] | None,
        typer.Option(
            help="A public name the demo is reached by, like demo.example.com (repeatable). The loopback "
            "names are always answered; any other Host gets 421."
        ),
    ] = None,
    race: Annotated[
        bool,
        typer.Option(
            "--race",
            help="Also mount the race (/api/race): it reads its model key from the environment and "
            "spends money per race, within its budgets.",
        ),
    ] = False,
    home: HomeOpt = None,
) -> None:
    """The public demo on this machine: its MCP links and each link's view of the UI, on one port. Anyone
    who reaches it holds every link, so it has no owner's view. On world v1 the links are /mcp/open and
    /mcp/scoped; on world v2 only /mcp/scoped, under scopes/v2/claude-code.toml, which never enters the
    owner's private project, as the hosted site serves it."""
    from .hosted import PublicLinkError, host_app, public_scopes

    sock = ports.hold_port(bind, port, "edgewise host --port {port}")
    store = shipped(store)
    if not store.is_file():
        _fail(f"{store}: no such store")
    h = Home(home or Path(".edgewise/host"))
    try:
        scopes, table = public_scopes(store)
        app_ = host_app(store, h, scopes=scopes, per_minute=per_minute, allowed_hosts=allowed_host, race=race)
    except (HostsError, PublicLinkError) as e:
        _fail(str(e))
    base = f"http://{_netloc(bind, port)}"
    names = ", ".join([*LOOPBACK_BINDS, *(allowed_host or [])])
    raced = f"  Race         {base}/api/race  (each race spends money, within its budgets)\n" if race else ""
    views = "".join(f"  {'UI, ' + name:<13}{base}/v/{name}/\n" for name in table)
    mcps = "".join(f"  {'MCP, ' + name:<13}{base}/mcp/{name}\n" for name in table)
    used = ", ".join(f"{name}: {scope_id}" for name, scope_id in table.items())
    adds = "\n               ".join(
        f"claude mcp add --transport http edgewise-{name} {base}/mcp/{name}"
        for name in sorted(table, key=lambda n: n != "scoped")  # the scoped link's line first
    )
    typer.echo(
        f"Edgewise demo on {base}  (Ctrl+C to stop)\n"
        f"{views}{mcps}{raced}"
        f"  Scopes       {used} (in {scopes})\n"
        f"  Claude Code: {adds}\n"
        f"  Answers to:  {names} (add a public name with --allowed-host)\n"
        f"  Your own view of everything, on this computer only: edgewise ui --home {h.root} --store {store}",
        err=True,
    )
    ports.serve_on(app_, sock, host=bind, port=port, log_level="warning", access_log=False)


def _say(line: str) -> None:
    typer.echo(line, err=True)


def _demo_file_missing(e: FileNotFoundError) -> NoReturn:
    """One sentence, not a traceback, when a file the demo is built from is in neither the working folder,
    the installed package nor the checkout (resources.shipped)."""
    _fail(
        f"edgewise demo cannot find {e.filename or e}, which it is built from: run it from the folder you "
        "cloned, or install the package with pip install <that folder> (a built package carries the file)."
    )


def _demo_ready(the_world: World, path: Path, h: Home) -> Any:
    """Seed the demo's agents on first run, make sure their grants (and the regions the README grants
    from) are there, and return the app to serve."""
    from .demo.download import committed
    from .demo.seed import ensure_grants, regions_due, seed, store_regions
    from .demo.worlds import clock
    from .hosted import host_app

    # The regions still to store are found first: that read of the store also gives its id, which the
    # seeding needs, so a later start opens world v2's store (about 0.6 s each) once for both. The store a
    # checkout commits is read and never written, so no region is stored in it.
    folder: Path | None = None
    if the_world.grant_scopes is not None and not committed(path):
        folder = shipped(the_world.grant_scopes)
    due: list[Path] | None = None
    unstored: Exception | None = None
    if folder is not None:
        try:
            due = regions_due(path, folder)
        except (RegionError, StoreError, ScopeError, OSError) as e:
            unstored = e
    started = time.monotonic()
    sessions = seed(h, path, the_world)
    if sessions:
        took = time.monotonic() - started
        _say(f"Two demo agents walked {sessions} questions in {clock(took)} (first run only).")
    grants = ensure_grants(h, path, {a: shipped(f) for a, f in the_world.agents.items()})
    if folder is not None:
        stored: list[str] = []
        if unstored is None:
            try:
                stored = store_regions(h, path, folder, due)
            except (RegionError, StoreError, ScopeError, OSError) as e:
                unstored = e
        if unstored is not None:
            _say(f"  The regions of {the_world.grant_scopes} were not stored ({unstored}).")
        elif stored:
            _say(
                f"Stored the regions of {len(stored)} scopes in {the_world.grant_scopes}, so grant issue "
                "on them works while the demo runs (first run only)."
            )
    links = {
        name: h.grant_path(agent, grants[agent].scope_id, grants[agent].store_id)
        for name, agent in the_world.links.items()
    }
    # The demo's links are the owner's own and it listens on 127.0.0.1 only, so it keeps the owner's view.
    return host_app(path, h, scopes=the_world.scope_dir(), grants=links, owner=True)


@demo_app.callback()
def demo(
    ctx: typer.Context,
    world: Annotated[
        str,
        typer.Option(help="v2: the bench's 3,949-node world, built on first use. v1: the 285-node world."),
    ] = "v2",
    store: Annotated[
        Path | None,
        typer.Option(help="The world's store (default: data/demo-v2.rl or data/demo.rl, as the world says)."),
    ] = None,
    port: Annotated[int, typer.Option(help="The one port: the UI and both MCP links.")] = 7470,
    open_browser: Annotated[bool, typer.Option("--open/--no-open", help="Open a browser.")] = True,
    download: Annotated[
        bool,
        typer.Option(
            "--download", help="World v2 only: fetch the prebuilt store (11 MB) instead of building it here."
        ),
    ] = False,
    home: HomeOpt = None,
) -> None:
    """One command, one world, one port: the world's store (built on first use), two demo agents with
    a few walks each, the UI, and MCP links any client can use. No key."""
    if ctx.invoked_subcommand is not None:
        return
    # The port is held from here, before the model fetch and the build, so nothing takes it meanwhile.
    sock = ports.hold_port("127.0.0.1", port, "edgewise demo --port {port}")
    ctx.call_on_close(sock.close)  # however the command ends

    from .demo import generate_v2
    from .demo.firstrun import fetch_model, model_of, model_on_disk, quiet_token_nudge
    from .demo.worlds import WORLDS, BuildError, build_v2, clock, store_path
    from .embed import EmbedderUnavailable

    quiet_token_nudge()
    the_world = WORLDS.get(world)
    if the_world is None:
        _fail(f"unknown world {world!r}; the worlds are {', '.join(WORLDS)}")
    path = store_path(the_world, store)
    if not path.is_file() and not the_world.built:
        _fail(f"{path}: no such store. Build it with: edgewise demo generate --world {world}")
    if not model_on_disk():
        try:
            fetch_model(*model_of(path, Path(generate_v2.SCHEMA_FILE)), _say)
        except FileNotFoundError as e:
            _demo_file_missing(e)
        except (EmbedderUnavailable, StoreError, SchemaError, OSError) as e:
            _fail(str(e))
    if download and not the_world.built:
        _say(f"Downloading applies to world v2 only; world {world} ships with the package.")
    elif download and not path.is_file():
        from .demo.download import fetch_world

        fetch_world(path, _say)
    if not path.is_file():
        _say(
            f"World {world} is not built here yet. Building it once, at {path}: every text is embedded on "
            "this machine, with no key."
        )
        try:
            took = build_v2(path, _say)
        except FileNotFoundError as e:
            _demo_file_missing(e)
        except (BuildError, StoreError, RegionError, SchemaError, ValueError, OSError) as e:
            _fail(f"the world {world} build failed: {e}")
        size = path.stat().st_size / 1e6
        _say(f"Built world {world} in {clock(took)}: {path}, {size:.0f} MB. From now on it starts at once.")
    try:
        app_ = _demo_ready(the_world, path, Home(home))
    except FileNotFoundError as e:
        _demo_file_missing(e)
    base = f"http://127.0.0.1:{port}"
    others = ", ".join(f"--world {w}" for w in WORLDS if w != world)
    _say(
        f"Edgewise demo, {the_world.about}, on {base}  (Ctrl+C to stop)\n"
        f"  UI           {base}/\n"
        f"  MCP, open    {base}/mcp/open\n"
        f"  MCP, scoped  {base}/mcp/scoped\n"
        f"  Claude Code: claude mcp add --transport http edgewise-scoped {base}/mcp/scoped\n"
        f"               claude mcp add --transport http edgewise-open {base}/mcp/open\n"
        f"  Other worlds: edgewise demo {others}"
    )
    if open_browser:
        import threading
        import webbrowser

        threading.Timer(1.5, lambda: webbrowser.open(base)).start()
    _serve_demo(app_, port, Home(home), path, sock)


def _serve_demo(app_: Any, port: int, h: Home, store: Path, sock: socket.socket | None = None) -> None:
    """Serve the demo on 127.0.0.1:``port``, on ``sock`` when the caller holds it already, recorded in
    the home as ``demo.json`` (running.py) while it runs, so ``edgewise install claude-code`` and the
    prompt hook find the port it really uses. A reader trusts the record only when its process lives
    and its port answers, so the moment before the server starts misleads nobody; a record of another
    demo that still answers is left alone."""
    from .running import home_root, remove_record, running_demo, write_record

    if sock is None:
        sock = ports.hold_port("127.0.0.1", port, "edgewise demo --port {port}")
    root = home_root(h.root)
    if running_demo(root) is None:
        write_record(root, host="127.0.0.1", port=port, store=store)
    try:
        ports.serve_on(app_, sock, host="127.0.0.1", port=port, log_level="warning", access_log=False)
    finally:
        remove_record(root)  # only a record this process wrote


# Settings (spec section 15) -------------------------------------------------------------------------------

settings_app = typer.Typer(
    no_args_is_help=True, help="The settings file, <home>/edgewise.toml: show, check, set, unset, keys, path."
)
config_app = typer.Typer(no_args_is_help=True, help="Checks of the settings file.")
app.add_typer(settings_app, name="settings")
app.add_typer(config_app, name="config")


def _given(ctx: typer.Context, param: str) -> bool:
    """Whether the user typed this option, as against Typer filling in its default. A default never hides
    the settings file or the environment: only an option actually given goes in as a flag."""
    source = ctx.get_parameter_source(param)
    return source is not None and source.name != "DEFAULT"


def _run_settings(
    ctx: typer.Context,
    home: Path | None,
    set_items: list[str] | None,
    widen: bool,
    file: Path | None,
    given: dict[str, tuple[Any, str]],
) -> Any:
    """This run's settings: the file, then the environment, then ``--set`` and each option the user gave
    (``given`` maps a settings key to its value and the option's name). A refusal is one sentence that
    names the key, the allowed values and the file line."""
    from . import settings as config

    flags: dict[str, Any] = {}
    try:
        flags.update(config.parse_assignments(set_items or ()))
        flags.update({key: value for key, (value, param) in given.items() if _given(ctx, param)})
        return config.load(home=home, file=file, flags=flags, widen=widen)
    except config.SettingsError as e:  # WideningRefused is one
        _fail(str(e))


@settings_app.command("show")
def settings_show(
    ctx: typer.Context,
    agent: Annotated[str | None, typer.Option(help="Also show this agent's own settings.")] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Plain JSON.")] = False,
    set_: SetOpt = None,
    widen: WidenSettingsOpt = False,
    settings_file: SettingsFileOpt = None,
    home: HomeOpt = None,
) -> None:
    """Every setting, its value and where the value came from (default, the file and its line, the
    environment, a flag)."""
    cfg = _run_settings(ctx, home, set_, widen, settings_file, {})
    try:
        typer.echo(json.dumps(cfg.as_dict(), indent=2) if as_json else cfg.format(agent))
    except ValueError as e:
        _fail(str(e))


def _check_report(home: Path | None, file: Path | None) -> None:
    from . import settings as config

    report = config.check(home=home, file=file)
    typer.echo(report.format())
    if not report.ok:
        raise typer.Exit(1)


@settings_app.command("check")
def settings_check(settings_file: SettingsFileOpt = None, home: HomeOpt = None) -> None:
    """Check the settings file: every problem with its line, and every value that gives access without
    your acknowledgement. Writes nothing. Exits 1 if there is anything to fix."""
    _check_report(home, settings_file)


@config_app.command("check")
def config_check(settings_file: SettingsFileOpt = None, home: HomeOpt = None) -> None:
    """The same as `edgewise settings check`: the settings file, with widening values flagged."""
    _check_report(home, settings_file)


def _change(
    updates: dict[str, Any],
    unset: list[str],
    widen: bool,
    file: Path | None,
    home: Path | None,
    dry_run: bool,
) -> None:
    from . import settings as config

    try:
        done = config.change(updates, unset=unset, home=home, file=file, widen=widen, dry_run=dry_run)
    except config.SettingsError as e:  # WideningRefused is one: it names the command that acknowledges it
        _fail(str(e))
    except OSError as e:
        _fail(str(e))
    for c in done.changes:
        typer.echo(c.describe())
    if not done.changes:
        typer.echo("Nothing changed.")
    elif dry_run:
        typer.echo(f"Nothing was written (--dry-run); {done.path} is as it was.")
    else:
        typer.echo(f"written: {done.path}")


@settings_app.command("set")
def settings_set(
    key: Annotated[str, typer.Argument(help="The setting, like lifecycle.history_param.")],
    value: Annotated[str, typer.Argument(help="Its new value.")],
    widen: Annotated[
        bool, typer.Option("--widen", help="Allow a value that gives someone more access (your step).")
    ] = False,
    dry_run: Annotated[bool, typer.Option("--dry-run", help="Say what would change; write nothing.")] = False,
    settings_file: SettingsFileOpt = None,
    home: HomeOpt = None,
) -> None:
    """Set one setting in the file. A value that gives access needs --widen; anything else needs nothing."""
    _change({key: value}, [], widen, settings_file, home, dry_run)


@settings_app.command("unset")
def settings_unset(
    key: Annotated[str, typer.Argument(help="The setting to put back to its default.")],
    widen: Annotated[
        bool, typer.Option("--widen", help="Allow it when the default gives more access (your step).")
    ] = False,
    dry_run: Annotated[bool, typer.Option("--dry-run", help="Say what would change; write nothing.")] = False,
    settings_file: SettingsFileOpt = None,
    home: HomeOpt = None,
) -> None:
    """Take one setting out of the file, so it has its default again."""
    _change({}, [key], widen, settings_file, home, dry_run)


@settings_app.command("keys")
def settings_keys() -> None:
    """Every setting: its default, what it allows, whether it can give access, and what it does."""
    from .settings import OPTIONS

    for opt in OPTIONS.values():
        default = opt.spec.render(opt.default_value())
        typer.echo(f"{opt.key}  (default {default}; {opt.spec.allowed()}; {opt.access})")
        typer.echo(f"    {opt.doc}")


@settings_app.command("path")
def settings_path_cmd(home: HomeOpt = None) -> None:
    """Where the settings file is, or would be."""
    from .settings import settings_path

    typer.echo(settings_path(home))


# Lifecycle: the owner's marks (spec section 6) ----------------------------------------------------------
#
# Every write goes through the library function the spec names, so the CLI, the UI and a script leave the
# same log entries and receipts. A refusal prints the library's own sentence and exits 1; nothing here
# prints a traceback for a refusal, and nothing names an item the owner did not name himself.

MARK_WORDS = ("outdated", "live", "expires", "badge", "tag")
BADGES = ("truth", "verified", "draft", "decision")


def _refusals() -> tuple[type[Exception], ...]:
    """The errors the lifecycle library raises for something the owner asked for, which print as a
    sentence. Imported late, so a command that never touches the lifecycle never imports it."""
    from .lifecycle import FactError, LifecycleError
    from .lifecycle import compile as compile_
    from .lifecycle import rules as rules_
    from .settings import SettingsError

    return (
        LifecycleError,
        FactError,
        SettingsError,
        rules_.RulesError,
        compile_.SelectError,
        StoreError,
        RegionError,
        GrantError,
        ScopeError,
        OwnerError,
        OSError,
    )


def _store_id(store: Path) -> str:
    try:
        with Store.open(shipped(store), read_only=True) as st:
            return st.meta.store_id
    except StoreError as e:
        _fail(str(e))


def _write_marks(
    store: Path, home: Path | None, ids: tuple[str, ...], build: Callable[[], list[Any]], said: str
) -> None:
    """Check the ids, write ``build()``'s marks as one batch, and say what was written."""
    from . import lifecycle

    h = Home(home)
    try:
        with Store.open(shipped(store), read_only=True) as st:
            need_items(st, *ids)
            sid = st.meta.store_id
        written = lifecycle.mark_many(h, sid, build())
    except _refusals() as e:
        _fail(str(e))
    first, last = written[0].seq, written[-1].seq
    entry = f"log entry {first}" if first == last else f"log entries {first} to {last}"
    typer.echo(f"{said}  ({entry})")


def _parse_date(value: str | None, what: str) -> str:
    from . import lifecycle

    try:
        return lifecycle.normalize_at(value or "")
    except lifecycle.FactError as e:
        _fail(f"{what}: {e}.")


@app.command("mark")
def mark_cmd(
    item: Annotated[str, typer.Argument(help="The item id, like Ticket:QRY-12.")],
    what: Annotated[str, typer.Argument(help=f"One of: {', '.join(MARK_WORDS)}.")],
    value: Annotated[
        str | None, typer.Argument(help="The date for expires, the badge for badge, the tag for tag.")
    ] = None,
    replaced_by: Annotated[
        str | None, typer.Option("--replaced-by", help="With outdated: the item that replaces it.")
    ] = None,
    on: Annotated[
        str | None, typer.Option("--on", help="With outdated: the date it was replaced, like 2026-11-03.")
    ] = None,
    store: StoreOpt = Path("data/demo.rl"),
    home: HomeOpt = None,
) -> None:
    """Write your word about one item: outdated (with --replaced-by and --on), live, expires, badge or tag.

    Your word beats every rule and every note, so `mark X live` rescues one item from a bulk rule.
    `edgewise unmark` withdraws it again."""
    from .lifecycle import Mark

    if what not in MARK_WORDS:
        _fail(f"Mark an item {', '.join(MARK_WORDS[:-1])} or {MARK_WORDS[-1]}, not {what!r}.")
    if what != "outdated" and (replaced_by is not None or on is not None):
        _fail("--replaced-by and --on go with outdated only.")
    if what in ("expires", "badge", "tag") and not value:
        _fail(
            f"Say the {'date' if what == 'expires' else 'badge' if what == 'badge' else 'tag'}: "
            f"edgewise mark {item} {what} <value>."
        )
    if what in ("outdated", "live") and value is not None:
        _fail(f"`{what}` takes no value after it.")
    at = _parse_date(on, "--on")
    ids = (item, *((replaced_by,) if replaced_by else ()))

    def build() -> list[Any]:
        if what == "outdated":
            rows = [Mark(item, "status", "outdated", at=at)]
            if replaced_by:
                rows.append(Mark(item, "replaced_by", replaced_by, at=at))
            return rows
        if what == "live":
            return [Mark(item, "status", "live")]
        if what == "expires":
            return [Mark(item, "expires", _parse_date(value, "the date"))]
        if what == "badge":
            word = (value or "").strip().lower()
            if word not in BADGES:
                _fail(f"A badge is one of {', '.join(BADGES)}, not {value!r}.")
            return [Mark(item, "decision", "yes") if word == "decision" else Mark(item, "tier", word)]
        return [Mark(item, "tag", value or "", op="add")]

    said = {
        "outdated": f"{item} is outdated"
        + (f", replaced by {replaced_by}" if replaced_by else "")
        + (f", from {at}" if at else ""),
        "live": f"{item} is live, whatever a rule or a note says",
        "expires": f"{item} expires {value}",
        "badge": f"{item} has the badge {value}",
        "tag": f"{item} has the tag {value}",
    }[what]
    _write_marks(store, home, ids, build, said)


@app.command("unmark")
def unmark_cmd(
    item: Annotated[str, typer.Argument(help="The item id.")],
    field: Annotated[
        str,
        typer.Argument(
            help="What to withdraw: status, expires, replaced_by, badge (or truth, verified, draft, "
            "decision), tag, alias, conflict, pin, same_as."
        ),
    ],
    value: Annotated[str | None, typer.Argument(help="For a tag, alias or conflict: which one.")] = None,
    store: StoreOpt = Path("data/demo.rl"),
    home: HomeOpt = None,
) -> None:
    """Withdraw your word about an item, so the rule or note under it shows through.

    That is not the same as `mark X live`, which overrides everything below."""
    from .lifecycle import FIELDS, Mark

    names = ("badge", "truth", "verified", "draft", "decision")
    if field not in (*FIELDS, *names):
        _fail(f"Nothing to withdraw called {field!r}. Try one of: {', '.join((*FIELDS[:8], 'badge'))}.")

    def build() -> list[Any]:
        if field in names:
            word = field if field != "badge" else (value or "").strip().lower()
            if word in ("truth", "verified", "draft"):
                return [Mark(item, "tier", op="clear")]
            if word == "decision":
                return [Mark(item, "decision", op="clear")]
            return [Mark(item, "tier", op="clear"), Mark(item, "decision", op="clear")]
        return [Mark(item, field, value or "", op="clear")]

    _write_marks(store, home, (item,), build, f"{item}: your word about {field} is withdrawn")


@app.command("untag")
def untag_cmd(
    item: Annotated[str, typer.Argument(help="The item id.")],
    tag: Annotated[str, typer.Argument(help="The tag to take off.")],
    store: StoreOpt = Path("data/demo.rl"),
    home: HomeOpt = None,
) -> None:
    """Take a tag off an item, whoever put it there."""
    from .lifecycle import Mark

    _write_marks(
        store,
        home,
        (item,),
        lambda: [Mark(item, "tag", tag, op="remove")],
        f"{item} no longer has the tag {tag}",
    )


@app.command("alias")
def alias_cmd(
    name: Annotated[str, typer.Argument(help="The name, like Bob.")],
    item: Annotated[str, typer.Argument(help="The item it names, like Person:rchen.")],
    store: StoreOpt = Path("data/demo.rl"),
    home: HomeOpt = None,
) -> None:
    """Give an item another name: a question that uses it finds the item."""
    from .lifecycle import Mark

    _write_marks(
        store, home, (item,), lambda: [Mark(item, "alias", name, op="add")], f'"{name}" now names {item}'
    )


@app.command("same")
def same_cmd(
    first: Annotated[str, typer.Argument(help="The item that is the same as the second.")],
    second: Annotated[str, typer.Argument(help="The canonical item.")],
    store: StoreOpt = Path("data/demo.rl"),
    home: HomeOpt = None,
) -> None:
    """Say two items are one (one person in two systems). The first reads as the second."""
    from .lifecycle import Mark

    if first == second:
        _fail("An item is the same as itself already.")
    _write_marks(
        store,
        home,
        (first, second),
        lambda: [Mark(first, "same_as", second)],
        f"{first} is the same as {second}",
    )


@app.command("pin")
def pin_cmd(
    item: Annotated[str, typer.Argument(help="The item to lead the brief with.")],
    topic: Annotated[str, typer.Argument(help='The topic words, like "csv export".')],
    store: StoreOpt = Path("data/demo.rl"),
    home: HomeOpt = None,
) -> None:
    """Pin an item as the source of truth for a topic: a question with every topic word leads with it."""
    from .lifecycle import Mark

    _write_marks(store, home, (item,), lambda: [Mark(item, "pin", topic)], f'{item} is pinned for "{topic}"')


@app.command("unpin")
def unpin_cmd(
    item: Annotated[str, typer.Argument(help="The pinned item.")],
    store: StoreOpt = Path("data/demo.rl"),
    home: HomeOpt = None,
) -> None:
    """Withdraw your pin for an item."""
    from .lifecycle import Mark

    _write_marks(store, home, (item,), lambda: [Mark(item, "pin", op="clear")], f"{item} is no longer pinned")


@app.command("conflict")
def conflict_cmd(
    first: Annotated[str, typer.Argument(help="One item.")],
    second: Annotated[str, typer.Argument(help="The item it disagrees with.")],
    store: StoreOpt = Path("data/demo.rl"),
    home: HomeOpt = None,
) -> None:
    """Flag two live items that disagree: a brief that mentions either shows both, with their dates."""
    from .lifecycle import Mark

    if first == second:
        _fail("An item cannot conflict with itself.")
    _write_marks(
        store,
        home,
        (first, second),
        lambda: [Mark(first, "conflict", second, op="add")],
        f"{first} and {second} are flagged as disagreeing",
    )


@app.command("unconflict")
def unconflict_cmd(
    first: Annotated[str, typer.Argument(help="One item.")],
    second: Annotated[str, typer.Argument(help="The other.")],
    store: StoreOpt = Path("data/demo.rl"),
    home: HomeOpt = None,
) -> None:
    """Take the conflict flag off two items, whichever way round it was written."""
    from .lifecycle import Mark

    _write_marks(
        store,
        home,
        (first, second),
        lambda: [Mark(first, "conflict", second, op="remove"), Mark(second, "conflict", first, op="remove")],
        f"{first} and {second} are no longer flagged",
    )


# Lifecycle: the rules file (spec sections 3 and 6) -------------------------------------------------------

rules_app = typer.Typer(
    no_args_is_help=True,
    help="The rules file: what is outdated, replaced, badged, named and pinned, and what each agent sees.",
)
app.add_typer(rules_app, name="rules")

RulesFileOpt = Annotated[
    Path | None,
    typer.Option("--file", help="The rules file (default: <home>/rules/<store id>.rules)."),
]
WidenRulesOpt = Annotated[
    bool,
    typer.Option("--widen", help="Allow a text that gives an agent more than it had (the owner's step)."),
]
LiftOpt = Annotated[
    list[str] | None,
    typer.Option(
        "--lift", help='A floor folder to lift, like "Personal" (repeatable, one folder at a time).'
    ),
]


def _instant(as_of: str | None) -> str:
    from . import lifecycle

    try:
        return lifecycle.as_of_instant(as_of)
    except lifecycle.FactError as e:
        _fail(f"--as-of: {e}.")


@rules_app.command("check")
def rules_check(
    file: RulesFileOpt = None,
    store: StoreOpt = Path("data/demo.rl"),
    widen: WidenRulesOpt = False,
    lift: LiftOpt = None,
    home: HomeOpt = None,
) -> None:
    """Read the rules file and say what is wrong with it, line by line. Writes nothing.

    An error stops `rules apply`. A warning lets it through. A held line is in a folder's own file and
    waits for you to adopt it."""
    h = Home(home)
    try:
        sid = _store_id(store)
        rt = read_rules(h, sid, file)
        with Store.open(shipped(store), read_only=True) as st:
            found = check_files(st, h, rt, widen=widen, lift=lift or ())
    except _refusals() as e:
        _fail(str(e))
    status, lines = found[0], found[1:]
    for line in lines:
        typer.echo(line)
    lines_n = sum(
        1
        for t in rt.files.values()
        for line in t.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    )
    problems = sum(1 for line in lines if line.startswith("error:"))
    if status == "error":
        typer.echo(
            f"{problems} {'error' if problems == 1 else 'errors'} in {lines_n} lines; "
            "`rules apply` would refuse."
        )
        raise typer.Exit(1)
    typer.echo(f"ok: {lines_n} lines" + (" (with the warnings above)" if lines else ", nothing to fix") + ".")


@rules_app.command("preview")
def rules_preview(
    file: RulesFileOpt = None,
    store: StoreOpt = Path("data/demo.rl"),
    scopes: ScopesOpt = Path("scopes"),
    as_of: AsOfOpt = None,
    home: HomeOpt = None,
) -> None:
    """What `rules apply` would do, per region and per agent, in counts. Writes nothing."""
    from .lifecycle import compile as compile_

    h = Home(home)
    try:
        sid = _store_id(store)
        rt = read_rules(h, sid, file)
        ids_from_refused(rt)
        with Store.open(shipped(store), read_only=True) as st:
            found = check_files(st, h, rt, widen=True, lift=())
            if found[0] == "error":
                typer.echo("\n".join(found[1:]))
                _fail("The text has errors; run `edgewise rules check` for them.")
            pv = compile_.preview(st, h, rt.files, scopes=stored_scopes(st, h, scopes), as_of=_instant(as_of))
    except _refusals() as e:
        _fail(str(e))
    typer.echo(pv.report())
    if pv.unchanged:
        typer.echo("This is the text in force already; applying it records nothing.")
    elif pv.widens:
        typer.echo("This text widens: `rules apply --widen` is the owner's step for it.")


@rules_app.command("apply")
def rules_apply(
    file: RulesFileOpt = None,
    store: StoreOpt = Path("data/demo.rl"),
    scopes: ScopesOpt = Path("scopes"),
    widen: WidenRulesOpt = False,
    lift: LiftOpt = None,
    pin_ids: Annotated[
        str | None,
        typer.Option(
            "--pin-ids",
            help="Home file line numbers, like 7,9: write what those lines match over the whole store as "
            "your own facts, so regions that hide the selected data still get them.",
        ),
    ] = None,
    as_of: AsOfOpt = None,
    home: HomeOpt = None,
) -> None:
    """Record the rules file: fences, the compiled scopes, and one receipted entry in the lifecycle log.

    Narrowing lines apply at once. A text that gives an agent more than it had stops with its preview
    unless you pass --widen. Lifecycle lines take effect at the next call; fences and scopes need
    `edgewise region refresh`."""
    from .lifecycle import compile as compile_

    h = Home(home)
    at = _instant(as_of)
    try:
        sid = _store_id(store)
        rt = read_rules(h, sid, file)
        ids_from_refused(rt)
        with Store.open(shipped(store), read_only=True) as st:
            found = check_files(st, h, rt, widen=widen, lift=lift or ())
            if found[0] == "error":
                typer.echo("\n".join(found[1:]))
                _fail("The text has errors, so nothing was applied. Fix them, or see `edgewise rules check`.")
            stored = stored_scopes(st, h, scopes)
            pv = compile_.preview(st, h, rt.files, scopes=stored, as_of=at)
        if pv.widens and not widen:
            typer.echo(pv.report())
            _fail(
                "This text gives an agent more than it had, so nothing was applied. Read the lines above, "
                "then run again with --widen."
            )
        with Store.open(shipped(store), read_only=not pv.fences_changed) as st:
            done = compile_.apply(st, h, rt.files, widen=widen, scopes=stored, as_of=at)
            pinned = pin_rule_ids(st, h, rt, pin_ids, at) if pin_ids else 0
    except compile_.Widens as e:
        typer.echo(e.preview.report())
        _fail("This text gives an agent more than it had, so nothing was applied. Run again with --widen.")
    except _refusals() as e:
        if _locked(e):
            _fail(
                _busy(
                    store,
                    "rules apply (its fences live in the store)",
                    also=", or, if that server is edgewise ui, apply the same text on its Rules page",
                )
            )
        _fail(str(e))
    typer.echo(done.preview.report())
    if done.entry is None:
        typer.echo("Nothing changed: this is the text in force already, so nothing was recorded.")
    else:
        typer.echo(f"applied: log entry {done.entry.seq}, rules {done.preview.digest[:12]}")
    if done.fences_written:
        typer.echo(f"  fences written: {len(done.fence_rows)}")
    for path in done.written:
        typer.echo(f"  scope written: {path}")
    for path in done.removed:
        typer.echo(f"  scope removed: {path}")
    if pinned:
        typer.echo(f"  {pinned} facts from lines {pin_ids} written as your own, in every region")


@rules_app.command("adopt")
def rules_adopt(
    folder: Annotated[
        str, typer.Argument(help="The folder whose rules file to adopt lines from, like Work.")
    ],
    lines: Annotated[
        str | None, typer.Option("--lines", help="Only these line numbers of the folder's file, like 2,4.")
    ] = None,
    file: RulesFileOpt = None,
    store: StoreOpt = Path("data/demo.rl"),
    scopes: ScopesOpt = Path("scopes"),
    widen: WidenRulesOpt = False,
    home: HomeOpt = None,
) -> None:
    """Copy the lines a folder's own rules file holds back into your file. Adopting widens by definition,
    so without --widen this shows the lines and what they would do, and writes nothing."""
    import re as re_

    from .lifecycle import compile as compile_
    from .lifecycle import rules as rules_

    h = Home(home)
    name = folder if folder.startswith("folder:") else f"folder:{folder}"
    try:
        wanted = [int(n) for n in re_.split(r"[,\s]+", lines.strip()) if n] if lines else None
    except ValueError:
        _fail("--lines takes line numbers, like 2,4.")
    try:
        sid = _store_id(store)
        rt = read_rules(h, sid, file)
        if name not in rt.files:
            others = ", ".join(n for n in rt.files if n != HOME_FILE) or "none"
            _fail(f"No rules file of {name} is in force. The folders with one: {others}.")
        held = [
            (n, t)
            for f, n, t in compile_.held_lines(rt.files)
            if f == name and (wanted is None or n in wanted)
        ]
        adopted = compile_.adopt(rt.files, name, wanted)
        with Store.open(shipped(store), read_only=True) as st:
            pv = compile_.preview(st, h, adopted, scopes=stored_scopes(st, h, scopes))
        if not held or adopted == rt.files:
            typer.echo(
                f"{name} holds no lines waiting for you" + (" (or you have them already)." if held else ".")
            )
            return
        typer.echo(f"{name} holds {len(held)} {'line' if len(held) == 1 else 'lines'} that wait for you:")
        for n, text in held:
            typer.echo(f"  line {n}: {text}")
        typer.echo(pv.report())
        if not widen:
            typer.echo(
                "Nothing was written. Adopting widens by definition; run again with --widen to adopt them."
            )
            return
        with Store.open(shipped(store), read_only=not pv.fences_changed) as st:
            done = compile_.apply(st, h, adopted, widen=True, scopes=stored_scopes(st, h, scopes))
        from . import durable

        text = adopted[HOME_FILE]
        durable.replace(rt.path, text.encode("utf-8"))
        assert isinstance(rules_.parse(text), rules_.Program)
    except _refusals() as e:
        _fail(str(e))
    typer.echo(f"adopted: log entry {done.entry.seq if done.entry else 'none'}; your rules file is {rt.path}")


# Lifecycle: facts, the log, proposals and path memory (spec sections 2.5, 6 and 11) ---------------------

lifecycle_app = typer.Typer(no_args_is_help=True, help="The lifecycle log and what it says about an item.")
proposals_app = typer.Typer(
    invoke_without_command=True,
    help="What agents proposed: list them, then `accept` or `reject` one by its number.",
)
app.add_typer(lifecycle_app, name="lifecycle")
app.add_typer(proposals_app, name="proposals")


def _who(f: Any) -> str:
    """Where a fact came from, as the owner reads it."""
    if f.source == "owner":
        return "you"
    if f.source == "rule":
        line = f.actor.rpartition(":")[2]
        file = "" if f.origin in ("", "home") else f" of {f.origin}"
        return f"rules line {line}{file}"
    if f.source == "note":
        return f"the note {f.origin or f.actor}"
    if f.source == "export":
        return "an export"
    return f"agent {f.actor} (a proposal)"


def _fact_text(f: Any) -> str:
    what = f"{f.op} {f.field}" + (f" {f.value}" if f.value else "")
    when = f", from {f.at}" if f.at else ""
    return f"{_who(f)}: {what}{when}"


def _show_item(st: Store, h: Home, sid: str, item: str, at: str, cfg: Any = None) -> None:
    from . import lifecycle

    facts = facts_about(st, h, sid, item, at)
    if not facts:
        typer.echo("  no fact says anything about it: it is live, with no badge.")
        return
    for w in lifecycle.explain(facts, at, life_settings(h, cfg)):
        head = f"  {w.field}: {w.value if w.value is not None else '(none)'}"
        typer.echo(head)
        for f in sorted(w.facts, key=lambda f: (-f.rank, f.seq)):
            mark = "  <- decides" if w.fact is not None and f is w.fact else ""
            typer.echo(f"      {_fact_text(f)}{mark}")


@lifecycle_app.command("show")
def lifecycle_show(
    ctx: typer.Context,
    item: Annotated[str, typer.Argument(help="The item id.")],
    region_id: Annotated[
        str | None, typer.Option("--region", help="Only this region (an id or the start of one).")
    ] = None,
    store: StoreOpt = Path("data/demo.rl"),
    scopes: ScopesOpt = Path("scopes"),
    as_of: AsOfOpt = None,
    set_: SetOpt = None,
    widen: WidenSettingsOpt = False,
    settings_file: SettingsFileOpt = None,
    home: HomeOpt = None,
) -> None:
    """Every fact about an item, which one wins and why, and what each region shows of it."""
    h = Home(home)
    cfg = _run_settings(ctx, home, set_, widen, settings_file, {})
    at = _instant(as_of)
    try:
        with Store.open(shipped(store), read_only=True) as st:
            need_items(st, item)
            typer.echo(f"{item}  (as of {at})")
            _show_item(st, h, st.meta.store_id, item, at, cfg)
            seen = stored_region_views(st, h, scopes, item, at, region_id, cfg)
            if not seen:
                typer.echo("  no stored region holds it" + (f" under {region_id}." if region_id else "."))
            for rc, view in seen:
                users = _users(h, st, rc.id)
                typer.echo(f"  in region {rc.id} ({', '.join(users) or 'no grant'}): {view_line(view, item)}")
    except _refusals() as e:
        _fail(str(e))


@lifecycle_app.command("verify")
def lifecycle_verify(store: StoreOpt = Path("data/demo.rl"), home: HomeOpt = None) -> None:
    """Replay the lifecycle log: the hash chain, its signed head, and a receipt for every entry. Exits 1
    on any problem. A walker refuses to open on a log that does not verify."""
    from . import lifecycle
    from .lifecycle.log import read as read_log

    h = Home(home)
    try:
        sid = _store_id(store)
        problems = lifecycle.verify(h, sid)
        count = 0 if problems else len(read_log(h, sid).entries)
    except _refusals() as e:
        _fail(str(e))
    if problems:
        for line in problems:
            typer.echo(line)
        typer.echo(
            f"The lifecycle log does not verify ({len(problems)} problem{'s' * (len(problems) != 1)})."
        )
        raise typer.Exit(1)
    if not count:
        typer.echo("The lifecycle log is empty: nothing has been marked, applied or proposed.")
        return
    typer.echo(
        f"The lifecycle log verifies: {count} entries, the head is signed, every entry has its receipt."
    )


@rules_app.command("show")
def rules_show(
    ctx: typer.Context,
    item: Annotated[str, typer.Argument(help="The item id.")],
    store: StoreOpt = Path("data/demo.rl"),
    as_of: AsOfOpt = None,
    set_: SetOpt = None,
    widen: WidenSettingsOpt = False,
    settings_file: SettingsFileOpt = None,
    home: HomeOpt = None,
) -> None:
    """Every rules line and every fact that touches one item, and which one wins."""
    from . import lifecycle

    h = Home(home)
    cfg = _run_settings(ctx, home, set_, widen, settings_file, {})
    at = _instant(as_of)
    try:
        sid = _store_id(store)
        with Store.open(shipped(store), read_only=True) as st:
            need_items(st, item)
            in_force = lifecycle.applied_rules(h, sid)
            typer.echo(f"{item}  (as of {at}, rules {in_force.digest[:12] if in_force else 'none applied'})")
            if in_force is not None:
                touching = [f for f in owner_rule_facts(st, h, in_force.files, at) if f.subject == item]
                for f in touching:
                    typer.echo(f"  line {f.actor.rpartition(':')[2]}: {_fact_text(f).split(': ', 1)[1]}")
                if not touching:
                    typer.echo("  no rules line touches it.")
            _show_item(st, h, sid, item, at, cfg)
    except _refusals() as e:
        _fail(str(e))


def _state_word(p: Any) -> str:
    return {"open": "open", "accepted": "accepted", "rejected": "rejected"}[p.state]


@proposals_app.callback()
def proposals_list(
    ctx: typer.Context,
    show_all: Annotated[bool, typer.Option("--all", help="Also list the ones already answered.")] = False,
    store: StoreOpt = Path("data/demo.rl"),
    scopes: ScopesOpt = Path("scopes"),
    home: HomeOpt = None,
) -> None:
    """List what agents proposed. A proposal changes nothing until you accept it."""
    if ctx.invoked_subcommand is not None:
        return
    from . import lifecycle

    h = Home(home)
    try:
        sid = _store_id(store)
        shown = [p for p in lifecycle.proposals(h, sid) if show_all or p.state == "open"]
        for p in shown:
            e = p.entry
            what = f"{e.field} {e.value}" if e.value else e.field
            typer.echo(f"{e.seq:>4}  {_state_word(p):<8}  {e.actor}  {e.subject}  {what}  ({e.recorded})")
        if not shown:
            typer.echo("No open proposals." if not show_all else "No proposals.")
        else:
            typer.echo("`edgewise proposals accept N` makes one your own word; `reject N` closes it.")
        _list_learned_shortcuts(h, store, scopes)
    except _refusals() as e:
        _fail(str(e))


def _list_learned_shortcuts(h: Home, store: Path, scopes: Path) -> None:
    """Chain patterns agents used again and again, which you may write into the rules as a shortcut."""
    from . import pathmem

    try:
        with Store.open(shipped(store), read_only=True) as st:
            key = pathmem.derive_key(h.store_secret(st.meta.store_id))
            for scope in stored_scopes(st, h, scopes):
                found = region.load(st, scope.region_id)
                if found is None:
                    continue
                for p in pathmem.proposals(h.root, found.id, key=key, members_digest=found.members_digest):
                    who = ", ".join(p.agents)
                    typer.echo(
                        f"shortcut  {p.pattern}  used by {who} in {found.id}; add it to your rules to adopt"
                    )
    except (GrantError, pathmem.PathMemoryError):
        return  # no secret yet, or nothing was ever remembered: no shortcut to offer


def _answer_proposal(seq: int, store: Path, home: Path | None, *, accept: bool) -> None:
    from . import lifecycle

    h = Home(home)
    try:
        sid = _store_id(store)
        if accept:
            fact = lifecycle.accept(h, sid, seq)
            typer.echo(
                f"accepted {seq}: {fact.subject}: {fact.field} {fact.value}".rstrip() + " is now your word."
            )
        else:
            lifecycle.reject(h, sid, seq)
            typer.echo(f"rejected {seq}: nothing changed.")
    except _refusals() as e:
        _fail(str(e))


@proposals_app.command("accept")
def proposals_accept(
    seq: Annotated[int, typer.Argument(help="The proposal's number.")],
    store: StoreOpt = Path("data/demo.rl"),
    home: HomeOpt = None,
) -> None:
    """Make a proposal your own word: the log records your fact, citing the proposal."""
    _answer_proposal(seq, store, home, accept=True)


@proposals_app.command("reject")
def proposals_reject(
    seq: Annotated[int, typer.Argument(help="The proposal's number.")],
    store: StoreOpt = Path("data/demo.rl"),
    home: HomeOpt = None,
) -> None:
    """Close a proposal. Nothing changes."""
    _answer_proposal(seq, store, home, accept=False)


@memory_app.command("show")
def memory_show(
    agent: Annotated[str, typer.Argument(help="The agent's name.")],
    store: StoreOpt = Path("data/demo.rl"),
    home: HomeOpt = None,
) -> None:
    """What an agent's path memory holds, in counts: items, chain patterns and tiles. Never the questions."""
    from . import pathmem

    h = Home(home)
    try:
        with Store.open(shipped(store), read_only=True) as st:
            key = pathmem.derive_key(h.store_secret(st.meta.store_id))
            rows = []
            for r in region.all_regions(st):
                path = h.root / pathmem.DIR_NAME / agent / f"{r.id}.json"
                if not path.is_file():
                    continue
                status, state = pathmem._read(
                    path, agent, r.id, key
                )  # counts only: it never rewrites the file
                rows.append((r.id, status, state))
    except (GrantError, StoreError, pathmem.PathMemoryError) as e:
        _fail(str(e))
    if not rows:
        typer.echo(f"{agent} remembers nothing.")
        return
    for rid, status, state in rows:
        if status != "ok" or state is None:
            typer.echo(f"{rid}  the file does not verify; it is reset the next time {agent} asks")
        else:
            typer.echo(
                f"{rid}  {len(state.items)} items, {len(state.patterns)} patterns, {len(state.tiles)} tiles"
            )


@memory_app.command("clear")
def memory_clear(
    agent: Annotated[str, typer.Argument(help="The agent's name.")],
    region_id: Annotated[str | None, typer.Option("--region", help="Only this region.")] = None,
    home: HomeOpt = None,
) -> None:
    """Forget what an agent's path memory holds: all of it, or one region's."""
    from . import pathmem

    h = Home(home)
    try:
        if region_id is None:
            removed = pathmem.clear_agent(h.root, agent)
        else:
            folder = h.root / pathmem.DIR_NAME / agent
            others = {p.stem for p in folder.glob("*.json")} - {region_id} if folder.is_dir() else set()
            removed = pathmem.retain_regions(h.root, agent, others)
    except pathmem.PathMemoryError as e:
        _fail(str(e))
    where = f" in {region_id}" if region_id else ""
    typer.echo(f"{agent}: {removed} remembered {'region' if removed == 1 else 'regions'} cleared{where}.")


# The crew org chart ------------------------------------------------------------------------------------
# Owner-side commands only: none of them is an MCP tool, and none changes what a grant allows except
# `crew import`, which issues and revokes grants the way `edgewise grant issue` and `grant revoke` do.

crew_app = typer.Typer(
    no_args_is_help=True,
    help="A crew of agents as an org chart in the ledger: roles, tools and data, from the signed grants.",
)
app.add_typer(crew_app, name="crew")
CrewOpt = Annotated[
    str | None, typer.Option("--crew", help="Only this crew (default: every crew on the store).")
]
CrewStoreOpt = Annotated[
    Path | None, typer.Option("--store", help="The .rl store (default: the one the crew was imported on).")
]


def _cell(value: object) -> str:
    if value is None:
        return "-"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, int):
        return f"{value:,}"
    if isinstance(value, list | tuple):
        return ", ".join(str(v) for v in value) or "-"
    return str(value)


def _crew_table(rows: list[dict[str, object]], indent: str = "  ") -> None:
    if not rows:
        typer.echo(f"{indent}(no rows)")
        return
    cols = list(rows[0])
    cells = [[_cell(r.get(c)) for c in cols] for r in rows]
    widths = [max(len(c), *(len(row[i]) for row in cells)) for i, c in enumerate(cols)]
    typer.echo(indent + "  ".join(c.ljust(w) for c, w in zip(cols, widths, strict=True)).rstrip())
    for row in cells:
        typer.echo(indent + "  ".join(v.ljust(w) for v, w in zip(row, widths, strict=True)).rstrip())


def _cypher(statements: Sequence[crew.Statement]) -> None:
    """Each statement as it ran, values written in: paste a ledger one into `edgewise ledger query`."""
    seen: set[tuple[str, str]] = set()
    for st in statements:
        if (st.graph, st.text) in seen:
            continue
        seen.add((st.graph, st.text))
        typer.echo(f"\nCypher ({st.graph}):")
        for line in st.text.splitlines():
            typer.echo(f"  {line}")


def _crew_store(h: Home, store: Path | None, name: str | None) -> Path:
    return shipped(store) if store is not None else crew.store_of(h, name)


def _crew_errors() -> tuple[type[BaseException], ...]:
    return (crew.CrewError, GrantError, ScopeError, StoreError, RegionError, LedgerError, NarrowingError)


def _show_chart(h: Home, store: Path, names: list[str], ledger_file: Path | None) -> list[crew.Statement]:
    with Store.open(store) as st:
        recs = [r for r in crew.crews_on(h, st) if r["name"] in names]
        chart = crew.refresh(h, st, recs, ledger_file)
        budgets = crew.budget_lines(h, st, recs)
    rows, statement = crew.show(chart.path, names)
    _crew_table(rows)
    if budgets:
        typer.echo("\nBudgets, as each grant pins them:")
        for line in budgets:
            typer.echo(f"  {line}")
    return [statement]


def _configs(h: Home, rec: dict[str, Any], which: str, role: str | None = None) -> None:
    autogen = rec.get("framework") == "autogen"
    if which == "autogen" or (which == "both" and autogen):
        for key, text in crew.autogen_configs(h, rec):
            if role is None or key == role:
                typer.echo(f"\nAutoGen, {key} (autogen_ext McpWorkbench over stdio):\n")
                typer.echo(text.rstrip())
        return
    for key, crewai_text, langgraph_text in crew.configs(h, rec):
        if role is not None and key != role:
            continue
        if which in ("crewai", "both"):
            typer.echo(f"\nCrewAI, {key} (crewai_tools.MCPServerAdapter over stdio):\n")
            typer.echo(crewai_text.rstrip())
        if which in ("langgraph", "both"):
            typer.echo(f"\nLangGraph, {key} (langchain_mcp_adapters.MultiServerMCPClient over stdio):\n")
            typer.echo(langgraph_text.rstrip())


ConfigOpt = Annotated[
    str,
    typer.Option(
        "--config",
        help="Print each role's MCP client config: crewai, langgraph, autogen, both (crewai and langgraph; "
        "autogen for an AutoGen crew) or none.",
    ),
]


@crew_app.command("import")
def crew_import(
    folder: Annotated[
        Path,
        typer.Argument(
            help="The crew folder: CrewAI's crew.jsonc or config/agents.yaml, or AutoGen's team.json, "
            "and edgewise-crew.toml."
        ),
    ],
    store: StoreOpt = Path("data/demo-v2.rl"),
    yes: Annotated[
        bool,
        typer.Option("--yes", help="Apply a re-import's plan, revoking the grants it replaces or removes."),
    ] = False,
    config: ConfigOpt = "both",
    home: HomeOpt = None,
    ledger_file: LedgerOpt = None,
) -> None:
    """Give every agent of a CrewAI, AutoGen (or LangGraph) crew its own identity and grant on the store,
    and draw the crew into the ledger as an org chart. Run it again after editing the crew: it shows what
    would be added, changed and removed, and changes nothing without --yes."""
    if config not in ("crewai", "langgraph", "autogen", "both", "none"):
        _fail("--config takes crewai, langgraph, autogen, both or none.")
    h = Home(home)
    path = shipped(store)
    try:
        spec = crew.read_crew(folder)
        with Store.open(path) as st:
            plan = crew.plan(h, spec, st)
    except _crew_errors() as e:
        _fail(str(e))
    agents = len(spec.roles)
    kind = f" ({spec.layout})" if spec.framework == "autogen" else ""
    typer.echo(
        f"{spec.name}: {'an' if spec.framework == 'autogen' else 'a'} {spec.framework} crew{kind} of "
        f"{agents} agent{'s' if agents != 1 else ''}, on {path}"
    )
    for person in spec.people:
        typer.echo(f"{person} is a UserProxyAgent, a person: it gets no role and no grant.")
    typer.echo("")
    _crew_table(
        [
            {
                "role": s.key,
                "plan": s.action,
                "why": "; ".join(s.why) or ("new" if s.action == "add" else "-"),
            }
            for s in plan.steps
        ]
    )
    if plan.needs_yes and not yes:
        typer.echo("\nNothing was changed. Run again with --yes to apply this plan.")
        notes = []
        for s in plan.steps:
            if s.revokes is None:
                continue
            if s.action == "remove":
                notes.append(f"revokes the grant of {s.key}, who left the crew")
            elif s.takes_over:
                notes.append(
                    f"revokes the live grant {s.key} holds, which no crew issued, and issues a new one"
                )
            else:
                notes.append(f"revokes the grant {s.key} holds now and issues the new one")
        if notes:
            typer.echo(f"--yes also {'; '.join(notes)}.")
        return
    try:
        if plan.changes:
            done = crew.apply(h, path, plan)
            typer.echo(
                f"\nIssued {len(done.issued)} grant{'s' if len(done.issued) != 1 else ''}, revoked "
                f"{len(done.revoked)}. The crew's record: {crew.record_path(h, spec.name)}"
            )
        else:
            typer.echo(f"\nNothing to change: the grants match {folder}.")
        typer.echo(f"\nThe org chart ({crew.chart_path(h, ledger_file)}):\n")
        statements = _show_chart(h, path, [spec.name], ledger_file)
        rec = crew.load_record(h, spec.name)
    except _crew_errors() as e:
        if _locked(e):
            _fail(_busy(path, "crew import"))
        _fail(str(e))
    if rec is not None and config != "none":
        _configs(h, rec, config)
    _cypher(statements)


@crew_app.command("show")
def crew_show(
    name: Annotated[str | None, typer.Argument(help="The crew (default: every crew in the home).")] = None,
    store: CrewStoreOpt = None,
    home: HomeOpt = None,
    ledger_file: LedgerOpt = None,
) -> None:
    """The org chart: each role, who it reports to, its tools, its data and its limits, as the grants say."""
    h = Home(home)
    try:
        path = _crew_store(h, store, name)
        with Store.open(path) as st:
            names = [str(r["name"]) for r in crew.crews_on(h, st, name)]
        statements = _show_chart(h, path, names, ledger_file)
    except _crew_errors() as e:
        _fail(str(e))
    _cypher(statements)


@crew_app.command("config")
def crew_config(
    name: Annotated[str, typer.Argument(help="The crew.")],
    role: Annotated[str | None, typer.Option("--role", help="Only this role.")] = None,
    for_: Annotated[
        str, typer.Option("--for", help="crewai, langgraph, autogen or both (autogen for an AutoGen crew).")
    ] = "both",
    home: HomeOpt = None,
) -> None:
    """Each role's MCP client config: `edgewise serve` with that role's grant, for CrewAI, LangGraph or
    AutoGen. Config text only: nothing is installed."""
    h = Home(home)
    if for_ not in ("crewai", "langgraph", "autogen", "both"):
        _fail("--for takes crewai, langgraph, autogen or both.")
    try:
        rec = crew.load_record(h, name)
    except crew.CrewError as e:
        _fail(str(e))
    if rec is None:
        _fail(f"No crew {name} was imported in this home: run edgewise crew import <folder>.")
    if role is not None and role not in rec["roles"]:
        _fail(f"The crew {name} has no role {role}: the roles are {', '.join(sorted(rec['roles']))}.")
    _configs(h, rec, for_, role)


@crew_app.command("who-can-read")
def crew_who_can_read(
    target: Annotated[
        str, typer.Argument(help="A node id (Ticket:QRY-12), a label (Ticket) or a project key.")
    ],
    crew_name: CrewOpt = None,
    store: CrewStoreOpt = None,
    home: HomeOpt = None,
    ledger_file: LedgerOpt = None,
) -> None:
    """Which roles can read a node, a label or a project: the same answer as `edgewise who-can-see`,
    named by role, with each role's path to a node or its share of a label or a project."""
    h = Home(home)
    try:
        path = _crew_store(h, store, crew_name)
        with Store.open(path) as st:
            found = crew.who_can_read(h, st, crew.crews_on(h, st, crew_name), target, ledger_file)
    except _crew_errors() as e:
        _fail(str(e))
    reading = [r for r in found.readers if r.count]
    held = [r for r in found.readers if not r.count and r.held]
    roles = len(reading) + len(found.others)
    if found.kind == "node":
        typer.echo(f"{found.target}: {len(reading)} of {roles} roles can read it.")
        rows: list[dict[str, object]] = [
            {
                "role": r.role,
                "agent": r.agent,
                "grant": r.status,
                "region": r.region,
                "depth": r.depth,
                "path from a start node": r.path or "(every node of its labels)",
            }
            for r in reading
        ]
    else:
        what = "label" if found.kind == "label" else "project"
        some = "no role reads any of them"
        if reading:
            some = f"{len(reading)} of {roles} roles read some of them"
        typer.echo(f"{found.target} ({what}, {found.total:,} nodes): {some}.")
        rows = [
            {
                "role": r.role,
                "agent": r.agent,
                "grant": r.status,
                "region": r.region,
                "reads": f"{r.count:,} of {found.total:,}",
                "held back": r.held,
            }
            for r in reading
        ]
    if rows:
        typer.echo("")
        _crew_table(rows)
    for r in held:
        typer.echo(
            f"\n{r.role}'s region links to {'it' if found.kind == 'node' else f'{r.held:,} of them'}, but a "
            "fence or the sync holds that back: the walker never serves it."
        )
    inactive = [r.role for r in reading if not r.active]
    if inactive:
        typer.echo(
            f"\nNot now: the grant of {', '.join(inactive)} is not active, so the gate refuses every call."
        )
    unread = "Cannot read it" if found.kind == "node" else "Read none of them"
    typer.echo(f"\n{unread}: {', '.join(found.others) or 'none'}.")
    for role, why in found.unserved:
        typer.echo(f"Nothing at all for {role} now: {why}")
    _cypher(found.statements)


@crew_app.command("can")
def crew_can(
    role: Annotated[str, typer.Argument(help="The role, as named in the crew.")],
    tool: Annotated[str, typer.Argument(help="An Edgewise tool: find, walk, path, answer, why or brief.")],
    node: Annotated[str, typer.Argument(help="A node id, like Ticket:QRY-12.")],
    crew_name: CrewOpt = None,
    store: CrewStoreOpt = None,
    home: HomeOpt = None,
    ledger_file: LedgerOpt = None,
) -> None:
    """Would the gate let this role call this tool on this node? Asks the gate itself (Ratchet, with the
    role's own grant; its log line goes to a scratch file) and the walker's member set, then checks the
    org chart's Cypher gives the same answer. Exit 0: allowed; 1: refused; 2: the org chart disagrees."""
    h = Home(home)
    try:
        path = _crew_store(h, store, crew_name)
        with Store.open(path) as st:
            v = crew.can(h, st, crew.crews_on(h, st, crew_name), role, tool, node, ledger_file)
    except _crew_errors() as e:
        _fail(str(e))
    verb = "may" if v.allowed else "may not"
    typer.echo(f"{v.role} {verb} call {v.tool} on {v.node}.\n")
    gate = f"{v.gate}" + ("" if v.gate == "ALLOW" else f" ({v.reason}: {crew.deny_words(v.reason)})")
    if not v.exists:
        where = "no such node in the store"
    elif v.unserved is not None:
        where = f"{v.role}'s region is not served now: {v.unserved}"
    elif not v.linked:
        where = f"outside {v.role}'s region"
    elif v.held:
        where = f"linked to {v.role}'s region, but held back by a fence or the sync"
    else:
        where = f"in {v.role}'s region, {v.depth} step{'s' if v.depth != 1 else ''} from a start node"
        if v.depth is None:
            where = f"in {v.role}'s region"
    lines = [
        (f"gate (Ratchet, {v.agent}'s grant):", gate),
        ("node (the walker's members):", where),
        ("org chart (Cypher below):", "allowed" if v.chart else "refused"),
    ]
    wide = max(len(label) for label, _ in lines)
    for label, said in lines:
        typer.echo(f"  {label:<{wide}}  {said}")
    if v.agrees:
        typer.echo("\nThe org chart agrees with the gate and the walker.")
    else:
        typer.echo(
            "\nThe org chart DISAGREES with the gate and the walker; they decide. "
            "Run: edgewise crew import <folder>"
        )
    _cypher(v.statements)
    if not v.agrees:
        raise typer.Exit(2)
    if not v.allowed:
        raise typer.Exit(1)


@crew_app.command("drift")
def crew_drift(
    since: Annotated[
        str, typer.Option("--since", help="How far back to read the receipts: 30d, 7d or 24h.")
    ] = "30d",
    crew_name: CrewOpt = None,
    store: CrewStoreOpt = None,
    home: HomeOpt = None,
    ledger_file: LedgerOpt = None,
    ledger_only: Annotated[
        bool,
        typer.Option(
            "--ledger-only",
            help="Read the ledger file as it is (a copy from the machine the crew runs on): no sync, no "
            "check against the chain or the grants, no narrower grant proposed.",
        ),
    ] = False,
) -> None:
    """Granted against exercised, per role: what each grant allows beside what its receipts show the role
    used, and the narrower grant `edgewise ratchet` would propose from the same receipts."""
    h = Home(home)
    try:
        if ledger_only:
            found = crew.drift_from_ledger(
                Path(ledger_file) if ledger_file else crew.chart_path(h),
                [crew_name] if crew_name else None,
                since,
            )
        else:
            path = _crew_store(h, store, crew_name)
            with Store.open(path) as st:
                found = crew.drift(h, st, path, crew.crews_on(h, st, crew_name), since, ledger_file)
    except _crew_errors() as e:
        _fail(str(e))
    start = (ratchet.now() - ratchet.parse_since(since)).date().isoformat()
    typer.echo(f"Granted against exercised, the last {ratchet.span_words(since)} (since {start}):\n")
    rows: list[dict[str, object]] = []
    for d in found.roles:
        r = d.row
        if not r:
            continue
        rows.append(
            {
                "role": d.role,
                "questions": r["questions"],
                "calls": r["calls"],
                "denied": r["denied"],
                "nodes seen": f"{r['nodes_seen']:,} of {r['region']:,}",
                "tools used": f"{len(r['tools_called'])} of {len(r['tools_granted'])}",
                "labels seen": f"{len(r['labels_seen'])} of {len(r['labels_granted'])}",
                "links followed": f"{len(r['links_followed'])} of {len(r['links_granted'])}",
            }
        )
    _crew_table(rows)
    typer.echo("\nGranted, never used:")
    for d in found.roles:
        r = d.row
        if not r:
            typer.echo(f"  {d.role}: {d.note}")
            continue
        unused_links = [x for x in r["links_granted"] if x not in r["links_followed"]]
        parts = [
            f"tools {', '.join(r['tools_unused'])}" if r["tools_unused"] else "",
            f"labels {', '.join(r['labels_unused'])}" if r["labels_unused"] else "",
            f"links {', '.join(unused_links)}" if unused_links else "",
        ]
        typer.echo(
            f"  {d.role}: {'; '.join(p for p in parts if p) or 'nothing: it used every tool, label and link'}"
        )
    refused = [d for d in found.roles if d.row and d.row["denied"]]
    if refused:
        typer.echo("\nRefused by the gate (calls outside the grant):")
        for d in refused:
            tools = ", ".join(d.row["tools_denied"])
            typer.echo(f"  {d.role}: {d.row['denied']} call{'s' if d.row['denied'] != 1 else ''} to {tools}")
    if not ledger_only:
        typer.echo(
            f"\nThe ratchet's narrower grant, from the same receipts (edgewise ratchet --since {since}):"
        )
        for d in found.roles:
            if d.proposal is None:
                typer.echo(f"  {d.role}: {d.note or 'no proposal'}")
                continue
            words = crew.proposal_words(d.proposal)
            typer.echo(f"  {d.role}: {'; '.join(words)}")
        typer.echo("  Issue one with: edgewise ratchet --agent <agent> --store <store> --since " + since)
    else:
        typer.echo("\n(--ledger-only: no sync, no check against the chain, no narrower grant proposed.)")
    _cypher(found.statements)


def _next_call(row: Mapping[str, Any], now: float) -> str:
    """When the role may next call the tool, worded as the guard words it (``14:05 UTC``, with the date on
    another day): after its window frees a call and its hours open, or now."""
    from .budgets import hours_minutes, next_start, when

    at = now
    if row["next_ms"] is not None:
        at = max(at, int(row["next_ms"]) / 1000)
    if row["hours"] is not None:
        start, end = hours_minutes(str(row["hours"]))
        minute = int(at % 86400 // 60)
        inside = start <= minute < end if start < end else minute >= start or minute < end
        if not inside:
            at = next_start(start, at)
    return "now" if at == now else when(at, now)


@crew_app.command("budgets")
def crew_budgets(
    crew_name: CrewOpt = None,
    store: CrewStoreOpt = None,
    home: HomeOpt = None,
    ledger_file: LedgerOpt = None,
) -> None:
    """Each role's budget, as its grant pins it, against what its receipts spent in the window that ends
    now: calls per tool, the hours a tool is open, each model pool's calls and characters, the calls the
    budget refused, and which roles share a tool that some role has used up."""
    h = Home(home)
    try:
        path = _crew_store(h, store, crew_name)
        with Store.open(path) as st:
            found = crew.budgets(h, st, path, crew.crews_on(h, st, crew_name), ledger_file)
    except _crew_errors() as e:
        _fail(str(e))
    now = found.now
    stamp = datetime.fromtimestamp(now, UTC).strftime("%Y-%m-%d %H:%M UTC")
    if not found.tools and not found.pools:
        typer.echo(
            'No role has a budget: add [agents.<name>.budget] or [models."<llm>"] to edgewise-crew.toml '
            "and import again."
        )
        _cypher(found.statements)
        return
    typer.echo(f"Budgets against the receipts, in each window that ends now ({stamp}):")
    if found.tools:
        typer.echo("\nTools:\n")
        rows: list[dict[str, object]] = []
        for r in found.tools:
            limit = [f"{r['max_calls']:,} per {r['per']}"] if r["max_calls"] is not None else []
            limit += [f"{r['hours']} UTC"] if r["hours"] is not None else []
            rows.append(
                {
                    "role": r["role"],
                    "tool": r["tool"],
                    "budget": ", ".join(limit),
                    "used": f"{r['used']:,} of {r['max_calls']:,}" if r["max_calls"] is not None else None,
                    "next call": _next_call(r, now),
                    "hours": None if r["hours"] is None else "open" if r["in_hours"] else "closed",
                    "refused": r["refused"],
                }
            )
        _crew_table(rows)
    if found.pools:
        typer.echo("\nModel pools:\n")
        _crew_table(
            [
                {
                    "pool": r["pool"],
                    "roles": r["roles"],
                    "calls": f"{r['calls']:,} of {r['max_calls']:,}"
                    if r["max_calls"] is not None
                    else r["calls"],
                    "characters": f"{r['chars']:,} of {r['max_chars']:,}"
                    if r["max_chars"] is not None
                    else r["chars"],
                    "per": r["per"],
                    "refused": r["refused"],
                }
                for r in found.pools
            ]
        )
    typer.echo("\nRoles that share a tool some role has used up:")
    if not found.shared:
        typer.echo("  none: no role has used up a tool's calls.")
    for r in found.shared:
        others = ", ".join(r["shared_with"]) or "no other role"
        typer.echo(
            f"  {r['role']} used up {r['tool']} ({r['used']:,} of {r['max_calls']:,} calls per {r['per']}); "
            f"also granted {r['tool']}: {others}."
        )
    _cypher(found.statements)


register_bench_v2(bench_app)
register_world(world_app)
register_anyrepo(world_app)
register_linear(world_app)
register_adopt(app)

if __name__ == "__main__":  # python -m edgewise.cli
    app()
