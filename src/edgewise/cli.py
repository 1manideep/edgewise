"""The ``edgewise`` command line. Commands that serve, import or bench are added as they are built."""

from __future__ import annotations

import json
import os
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, NoReturn

import typer

from . import audit, ledger, ratchet, region
from .bench.commands import register as register_bench_v2
from .embed import embedder_for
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
from .graphio import Workspace, dump_store, write_store
from .ledger import LedgerError
from .ratchet import NarrowingError
from .region import Region, RegionError
from .relay.cli import relay_app
from .resources import shipped
from .schema import Schema, SchemaError
from .scope import CompiledScope, Scope, ScopeError, compile_scope
from .store import Store, StoreError

app = typer.Typer(
    no_args_is_help=True, add_completion=False, help="Least-privilege context for agents, on Relate."
)
agent_app = typer.Typer(no_args_is_help=True, help="Agent identities.")
grant_app = typer.Typer(no_args_is_help=True, help="Grants: one agent, one scope, one store, an expiry.")
audit_app = typer.Typer(no_args_is_help=True, help="The hash-chained audit log.")
demo_app = typer.Typer(
    invoke_without_command=True,
    help="The made-up demo workspace. With no command: the UI on data/demo.rl, with demo agents and walks.",
)
import_app = typer.Typer(no_args_is_help=True, help="Build a store from other data.")
export_app = typer.Typer(no_args_is_help=True, help="Read a store's graph out.")
link_app = typer.Typer(no_args_is_help=True, help="Links for the HTTP server: one secret URL per grant.")
region_app = typer.Typer(
    no_args_is_help=True, help="Regions: the part of the graph each scope reaches, stored in the store."
)
bench_app = typer.Typer(no_args_is_help=True, help="The bench: arms A, B and C on the same questions.")
ledger_app = typer.Typer(
    no_args_is_help=True, help="The ledger: the audit chain as a Relate graph you can ask in Cypher."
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
app.add_typer(relay_app, name="relay")

SchemaOpt = Annotated[Path, typer.Option("--schema", help="The schema the store is built from.")]
OutOpt = Annotated[Path, typer.Option("--out", help="The .rl store to create.")]
OverwriteOpt = Annotated[bool, typer.Option("--overwrite", help="Replace the store if it exists.")]
HomeOpt = Annotated[
    Path | None, typer.Option("--home", help="State folder (default $EDGEWISE_HOME or ./.edgewise).")
]
StoreOpt = Annotated[Path, typer.Option("--store", help="The .rl store.")]
ScopesOpt = Annotated[Path, typer.Option("--scopes", help="Folder of scope files to look rules up in.")]
LedgerOpt = Annotated[
    Path | None, typer.Option("--ledger", help="The ledger file (default: ledger.rl in the home folder).")
]


def _fail(message: str) -> NoReturn:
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
            h, shipped(store), agent=agent, scope_path=shipped(scope), ttl_seconds=parse_ttl(ttl), human=human
        )
    except (GrantError, ScopeError, StoreError, RegionError, OSError) as e:
        _fail(str(e))
    expires = datetime.fromtimestamp(grant.expires_at, UTC).replace(microsecond=0).isoformat()
    typer.echo(f"grant  {h.grant_path(agent, grant.scope_id)}")
    typer.echo(f"token  {grant.token_id}")
    typer.echo(f"scope  {grant.scope_id}  expires {expires}")
    typer.echo(f"region {grant.region_id}")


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
def audit_verify(home: HomeOpt = None, ledger_file: LedgerOpt = None) -> None:
    """Replay the hash chain, then check that the ledger agrees with it entry by entry. Exits 1 if any
    line was edited, removed or reordered, or if the ledger says anything the chain does not."""
    h = Home(home)
    path = h.audit_path
    check = audit.verify(path)
    if not check.ok:
        _fail(f"BROKEN: the chain fails at entry {check.first_bad_line} of {check.entries} ({path})")
    typer.echo(f"ok: {check.entries} entries, chain intact ({path})")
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
        typer.Option(help="v1: the 200-node demo. v2: the bench's 4,000-node world with a private project."),
    ] = "v1",
    scale: Annotated[
        float,
        typer.Option(help="v2 only: multiplies the filler (0.25 is about 1,000 nodes, 25 about 100,000)."),
    ] = 1.0,
) -> None:
    """Build a made-up demo workspace, the regions of its scopes, and its markdown mirror."""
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
            sizes = _counts(region.by_label(region.members(st, a.region.id), st))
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
                for word, ids in (("joined", d.joined), ("left", d.left)):
                    if ids:
                        typer.echo(f"  {word}: {_counts(region.by_label(ids, st))}")


@region_app.command("add")
def region_add(
    files: Annotated[list[Path] | None, typer.Argument(help="Scope files.")] = None,
    store: StoreOpt = Path("data/demo.rl"),
    all_in: Annotated[
        Path | None, typer.Option("--all", help="Every scope file in this folder that fits the store.")
    ] = None,
) -> None:
    """Compute and store the region of each scope that is not stored yet. Run it before serving."""
    try:
        added = region.add(store, _scope_files(files, all_in))
    except (RegionError, StoreError) as e:
        _fail(str(e))
    _report_added(store, added, refresh=False)


@region_app.command("refresh")
def region_refresh(
    files: Annotated[list[Path] | None, typer.Argument(help="Scope files.")] = None,
    store: StoreOpt = Path("data/demo.rl"),
    all_in: Annotated[
        Path | None, typer.Option("--all", help="Every scope file in this folder that fits the store.")
    ] = None,
) -> None:
    """Recompute regions from today's data and say which nodes joined or left. Run it after an import."""
    try:
        added = region.add(store, _scope_files(files, all_in), refresh=True)
    except (RegionError, StoreError) as e:
        _fail(str(e))
    _report_added(store, added, refresh=True)


def _known_scopes(st: Store, home: Home, scopes: Path) -> dict[str, CompiledScope]:
    """Region id to compiled scope, from the scope files in ``scopes`` and the grants in ``home``."""
    texts = [path.read_text(encoding="utf-8") for path in sorted(scopes.glob("*.toml"))]
    texts += [g.scope_toml for g in list_grants(home) if g.store_id == st.meta.store_id]
    known: dict[str, CompiledScope] = {}
    for text in texts:
        try:
            compiled = compile_scope(Scope.from_toml(text), st.schema)
        except ScopeError:
            continue
        known[compiled.region_id] = compiled
    return known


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
                sizes = _counts(region.by_label(region.members(st, r.id), st))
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
            known = _known_scopes(st, Home(home), scopes)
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
            sightings = region.who_can_see(st, node_id, _known_scopes(st, h, scopes))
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
                typer.echo(f"{g.scope_id}: {region.why_not(st, scope, node_id)}")
    except (StoreError, RegionError, ScopeError, GrantError) as e:
        _fail(str(e))


@app.command("ratchet")
def ratchet_grant(
    agent: Annotated[str, typer.Option("--agent", help="The agent whose grant to narrow.")],
    since: Annotated[
        str, typer.Option("--since", help="How far back to read its calls: 7d, 24h or 90m.")
    ] = "7d",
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
    only on your yes, as a Ratchet attenuation, and the old grant stops working."""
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
        "The old grant is refused from now on. A server that uses it loads the new one when restarted: "
        f"{h.grant_path(agent, narrowed.scope_id)}"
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
        "data/demo-v2-crew.rl"
    ),
    scope_file: Annotated[
        Path, typer.Option("--scope", help="The scope of the grant the agent walked with.")
    ] = Path("bench/v2/scope-open.toml"),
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
    from .bench.arm_edgewise_v2 import CREW_STORE

    if store == CREW_STORE and not store.exists():
        _fail(f"There is no store at {store}. Arm E walks a store of its own: edgewise bench crew-store")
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
    store: Annotated[Path, typer.Option(help="The .rl store to serve.")] = Path("data/demo.rl"),
    grant: Annotated[Path | None, typer.Option(help="The grant file (stdio).")] = None,
    http: Annotated[
        bool, typer.Option("--http", help="Serve streamable HTTP links instead of stdio.")
    ] = False,
    host: Annotated[str, typer.Option(help="HTTP address to bind.")] = "127.0.0.1",
    port: Annotated[int, typer.Option(help="HTTP port.")] = 7480,
    allowed_host: Annotated[
        list[str] | None, typer.Option(help="Host header values the HTTP server accepts (repeatable).")
    ] = None,
    home: HomeOpt = None,
) -> None:
    """Serve the Edgewise tools over MCP: stdio for one grant, or HTTP with one link per grant."""
    from .mcp_server import http_app, serve_stdio

    h = Home(home)
    store = shipped(store)
    if not store.is_file():
        _fail(f"{store}: no such store")
    if not http:
        if grant is None:
            _fail("Pass --grant with the grant file to serve over stdio.")
        serve_stdio(store, grant, h)
        return
    import uvicorn

    typer.echo(
        f"Edgewise MCP on http://{host}:{port}/mcp/<link secret>  (edgewise link add makes one)", err=True
    )
    uvicorn.run(http_app(store, h, allowed_hosts=allowed_host), host=host, port=port, log_level="warning")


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


@bench_app.command("pawl-report")
def bench_pawl_report(
    set_id: Annotated[str, typer.Option("--set", help="The run set.")],
    out: Annotated[Path, typer.Option(help="Where run sets are.")] = Path("bench/results"),
    questions: Annotated[Path, typer.Option(help="Questions file.")] = Path(
        "src/edgewise/demo/pawl_questions.toml"
    ),
    schema: SchemaOpt = Path("pawl.schema.toml"),
    update_readme: Annotated[
        bool, typer.Option("--update-readme", help="Rewrite the README's Pawl block from this set.")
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
        if not update_pawl_readme(Path("README.md"), pawl_readme_block(summary, extra)):
            _fail("README.md has no Pawl block (<!-- pawl-sim:start --> ... <!-- pawl-sim:end -->).")
        typer.echo("README.md Pawl block updated")


@bench_app.command("report")
def bench_report(
    set_id: Annotated[str, typer.Option("--set", help="The run set.")],
    out: Annotated[Path, typer.Option(help="Where run sets are.")] = Path("bench/results"),
    questions: Annotated[Path | None, typer.Option(help="Questions file (default: the public 20).")] = None,
    scope_c: Annotated[Path, typer.Option(help="The scope out-of-grant items are counted against.")] = Path(
        "scopes/no-people.toml"
    ),
    update_readme: Annotated[
        bool, typer.Option("--update-readme", help="Rewrite the README's bench block.")
    ] = False,
) -> None:
    """Score a run set from its transcripts and write metrics.json, summary.json and report.md."""
    from .bench.report import counted_sets, write_report
    from .bench.report import update_readme as rewrite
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
        if not rewrite(Path("README.md"), summary, counted_sets(out)):
            _fail("README.md has no bench block (<!-- bench:start --> ... <!-- bench:end -->).")
        typer.echo("README.md bench block updated")


def _serve_ui(store: Path, home: Home, host: str, port: int, open_browser: bool) -> None:
    import threading
    import webbrowser

    import uvicorn

    from .ui_api import build_app

    store = shipped(store)
    if not store.is_file():
        _fail(f"{store}: no such store")
    url = f"http://{host}:{port}"
    typer.echo(f"Edgewise UI on {url}  (Ctrl+C to stop)", err=True)
    if open_browser:
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    uvicorn.run(build_app(store, home), host=host, port=port, log_level="warning")


@app.command("ui")
def ui(
    store: Annotated[Path, typer.Option(help="The .rl store to show.")] = Path("data/demo.rl"),
    host: Annotated[str, typer.Option(help="Address to bind; keep it local.")] = "127.0.0.1",
    port: Annotated[int, typer.Option(help="Port.")] = 7470,
    open_browser: Annotated[bool, typer.Option("--open/--no-open", help="Open a browser.")] = False,
    home: HomeOpt = None,
) -> None:
    """The status UI: the graph, agents and grants, live walks, receipts and the bench. Read-only."""
    _serve_ui(store, Home(home), host, port, open_browser)


@app.command("host")
def host(
    store: Annotated[Path, typer.Option(help="The .rl store to serve, read-only.")] = Path("data/demo.rl"),
    bind: Annotated[str, typer.Option("--host", help="Address to bind; keep it local.")] = "127.0.0.1",
    port: Annotated[int, typer.Option(help="Port.")] = 7490,
    per_minute: Annotated[int, typer.Option(help="Requests per client address per minute.")] = 120,
    home: HomeOpt = None,
) -> None:
    """The public demo on this machine: MCP links /mcp/open and /mcp/scoped, and the UI, on one port."""
    import uvicorn

    from .hosted import host_app

    store = shipped(store)
    if not store.is_file():
        _fail(f"{store}: no such store")
    h = Home(home or Path(".edgewise/host"))
    app_ = host_app(store, h, per_minute=per_minute)
    base = f"http://{bind}:{port}"
    typer.echo(
        f"Edgewise demo on {base}  (Ctrl+C to stop)\n"
        f"  UI           {base}/\n"
        f"  MCP, open    {base}/mcp/open\n"
        f"  MCP, scoped  {base}/mcp/scoped\n"
        f"  Claude Code: claude mcp add --transport http edgewise-demo {base}/mcp/scoped",
        err=True,
    )
    uvicorn.run(app_, host=bind, port=port, log_level="warning", access_log=False)


@demo_app.callback()
def demo(
    ctx: typer.Context,
    store: Annotated[Path, typer.Option(help="The demo store.")] = Path("data/demo.rl"),
    port: Annotated[int, typer.Option(help="UI port.")] = 7470,
    open_browser: Annotated[bool, typer.Option("--open/--no-open", help="Open a browser.")] = True,
    home: HomeOpt = None,
) -> None:
    """One command for a first look: demo agents and grants, a few walks, and the UI."""
    if ctx.invoked_subcommand is not None:
        return
    from .demo.seed import seed

    h = Home(home)
    store = shipped(store)
    if not store.is_file():
        _fail(f"{store}: no such store. Build it with: edgewise demo generate --seed 7")
    if not any(r.decision == "RESULT" for r in audit.read_receipts(h.audit_path)):
        typer.echo("Setting up two demo agents and walking a few questions (first run only)...", err=True)
        sessions = seed(h, store, shipped(Path("scopes")))
        typer.echo(f"{sessions} walks recorded in {h.audit_path}", err=True)
    _serve_ui(store, h, "127.0.0.1", port, open_browser)


register_bench_v2(bench_app)

if __name__ == "__main__":  # python -m edgewise.cli
    app()
