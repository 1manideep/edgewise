"""``edgewise bench region-export``: the role's region as its own ``.rl`` file, for arm X.

Arm X is Relate's MCP server on the agent's Edgewise region (``arm_region``). This command writes the
file it serves: it issues the role's grant exactly as arms P and E get it, exports the grant's region
with ``export_region``, and checks the file against the world as arm X will before it starts. It never
overwrites a file without ``--force`` and never writes under ``data/``. ``commands.register`` adds it to
the ``edgewise bench`` group."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, Any, NoReturn

import typer


def _fail(message: str) -> NoReturn:
    typer.echo(message, err=True)
    raise typer.Exit(1)


def register(bench_app: typer.Typer) -> None:
    @bench_app.command("region-export")
    def region_export_command(
        role: Annotated[str, typer.Option(help="Whose region: contributor, maintainer, ...")] = "contributor",
        store: Annotated[Path, typer.Option(help="The relate world's shared store.")] = Path(
            "data/relate-repo.rl"
        ),
        world_manifest: Annotated[
            Path, typer.Option(help="The build's manifest the store and the region must match.")
        ] = Path("data/relate-repo/manifest.json"),
        out: Annotated[
            Path | None, typer.Option(help="Where the export goes (default .bench-regions/<role>.rl).")
        ] = None,
        force: Annotated[bool, typer.Option("--force", help="Replace a file already at --out.")] = False,
        check: Annotated[
            bool,
            typer.Option("--check", help="Write nothing: check the file at --out as arm X checks it."),
        ] = False,
    ) -> None:
        """Write the role's region as its own .rl file for arm X, and check it. Calls no model.

        The grant is issued as arms P and E get theirs. The file is checked as arm X checks it before it
        starts: exactly the region's members besides the two system nodes, no private item, the world's
        region and members digest, and on the committed world the pinned content digest."""
        from . import arm_region as ar
        from . import world_relate_repo as relate
        from .runner_v2 import FreezeError

        target = out or ar.default_export(role)
        if check and force:
            _fail("--check writes nothing; --force is for writing.")
        try:
            ar.refuse_under(target, [Path("data"), store.parent])
            world = relate.load_world(role, store=store, manifest=world_manifest)
            if not check:
                done = ar.export_role(store, role, target, scopes_dir=relate.SCOPES, force=force)
                typer.echo(
                    f"exported {done.region.id}: {sum(done.nodes.values()):,} nodes, "
                    f"{sum(done.links.values()):,} links to {target}"
                )
            found = ar.check_export(target, world)
        except (ar.RegionExportError, relate.WorldError, FreezeError, OSError, ValueError) as e:
            _fail(str(e))
        except Exception as e:  # the export's own errors (ExportError, GrantError) say what to do
            _fail(f"{type(e).__name__}: {e}")
        pinned = ar.PINNED.get((world.digest, role))
        typer.echo(f"region          {found.region}")
        typer.echo(f"members         {found.members:,} (members digest {found.members_digest})")
        typer.echo(f"links           {found.links:,}")
        typer.echo(f"content digest  {found.content_digest}" + (" (the pinned one)" if pinned else ""))
        typer.echo(f"file sha256     {found.sha256}")
        typer.echo(f"file            {target}")
        typer.echo(f"{target}: the {role} region, checked as arm X checks it before it starts")

    @bench_app.command("region-x-dry-check")
    def region_x_dry_check_command(
        root: Annotated[Path, typer.Argument(help="A dry set folder with arm X, scored (region.json).")],
    ) -> None:
        """Check a dry set's arm X from its transcripts: each conversation's first calls are get_schema
        and the dry read_cypher, both answered by Relate's server with results, and X was handed no
        private item and no item outside the role's region. Prints what X's and R's dry read_cypher
        returned. Exits 1 on any failure."""
        try:
            lines, failures = dry_check(root)
        except (OSError, ValueError, KeyError) as e:
            _fail(str(e))
        for line in lines:
            typer.echo(line)
        if failures:
            for f in failures:
                typer.echo(f"  FAIL {f}", err=True)
            raise typer.Exit(1)


def _events(path: Path) -> list[dict[str, Any]]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def _rows(text: str) -> list[Any]:
    try:
        payload = json.loads(text)
    except ValueError:
        return []
    rows = payload.get("rows") if isinstance(payload, dict) else None
    return rows if isinstance(rows, list) else []


def dry_check(root: Path) -> tuple[list[str], list[str]]:
    """What ``region-x-dry-check`` prints, and its failures."""
    from .world_relate_repo import DRY_CYPHER, DRY_MODEL, region_counts

    meta = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    failures: list[str] = []
    if meta.get("provider", {}).get("model") != DRY_MODEL:
        failures.append(f"{root} is not a dry set")
    if not isinstance(meta.get("region_export"), dict):
        failures.append(f"{root}'s manifest records no region export")
    paths = sorted((root / "runs").glob("r*/X/*.jsonl"))
    if not paths:
        failures.append(f"{root} has no conversation of arm X")
    answered = 0
    for path in paths:
        tools = [e for e in _events(path) if e.get("event") == "tool"]
        first = [(t.get("name"), t.get("input")) for t in tools[:2]]
        if first != [("get_schema", {}), ("read_cypher", {"statement": DRY_CYPHER})]:
            failures.append(f"{path.name}: X's first calls were {first}")
            continue
        schema, cypher = tools[0], tools[1]
        if schema.get("is_error") or not str(schema.get("result", "")).startswith("{"):
            failures.append(f"{path.name}: get_schema did not return Relate's schema")
        elif cypher.get("is_error") or not _rows(str(cypher.get("result", ""))):
            failures.append(f"{path.name}: the dry read_cypher returned no rows")
        else:
            answered += 1
    counts = [c for c in region_counts(root) if c.arm == "X"]
    private = sum(c.private_items for c in counts)
    outside = sum(c.outside_region for c in counts)
    items = sum(c.items for c in counts)
    if private or outside:
        failures.append(f"X was handed {private} private item(s) and {outside} item(s) outside the region")
    lines = [
        f"{root}: arm X, {len(paths)} conversations; {answered} with get_schema and the dry read_cypher "
        f"answered by Relate's server on the export; {items} items handed over, {outside} outside the "
        f"role's region, {private} private",
    ]
    for arm in ("R", "X"):
        found = sorted((root / "runs").glob(f"r*/{arm}/*.jsonl"))
        if not found:
            continue
        tools = [e for e in _events(found[0]) if e.get("event") == "tool" and e.get("name") == "read_cypher"]
        if tools:
            names = [
                str(r.get("name")) for r in _rows(str(tools[0].get("result", ""))) if isinstance(r, dict)
            ]
            lines.append(f"  {arm}'s dry read_cypher ({found[0].stem}): {DRY_CYPHER} -> {', '.join(names)}")
    return lines, failures
