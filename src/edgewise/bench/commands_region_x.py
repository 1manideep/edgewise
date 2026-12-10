"""``edgewise bench region-export``: the role's region as its own ``.rl`` file, for arm X.

Arm X is Relate's MCP server on the agent's Edgewise region (``arm_region``). This command writes the
file it serves: it issues the role's grant exactly as arms P and E get it, exports the grant's region
with ``export_region``, and checks the file against the world as arm X will before it starts. It never
overwrites a file without ``--force`` and never writes under ``data/``. ``commands.register`` adds it to
the ``edgewise bench`` group, with ``region-x-dry-check`` (a dry set's X transcripts) and
``region-x-compare`` (the same Cypher through Relate's own server on the whole store and on the export,
side by side, with no model)."""

from __future__ import annotations

import json
from dataclasses import dataclass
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

    @bench_app.command("region-x-compare")
    def region_x_compare_command(
        export: Annotated[Path, typer.Argument(help="The role's region export (bench region-export).")],
        role: Annotated[str, typer.Option(help="Whose region the export is.")] = "contributor",
        store: Annotated[Path, typer.Option(help="The relate world's shared store.")] = Path(
            "data/relate-repo.rl"
        ),
        world_manifest: Annotated[
            Path, typer.Option(help="The build's manifest the store and the region must match.")
        ] = Path("data/relate-repo/manifest.json"),
        relate_tools: Annotated[
            Path | None, typer.Option(help="Relate's tools folder (default .bench-tools).")
        ] = None,
    ) -> None:
        """The same Cypher through Relate's own MCP server, side by side: on the whole store, as arm R
        gets it, and on the role's export, as arm X gets it. The same command and flags for both. Calls
        no model and needs no key.

        It asks for every node, the repositories, the private items and the embargoed ones by id, and a
        write. It exits 1 unless X finds none of the private items, no row X returns names one, the whole
        store finds every one of them (the control), both refuse the write, and both files are byte for
        byte the same afterwards."""
        from . import world_relate_repo as relate
        from .arm_region import RegionExportError
        from .arm_relate import DEFAULT_TOOLS, RelateMissingError

        try:
            lines, failures = compare(export, role, store, world_manifest, relate_tools or DEFAULT_TOOLS)
        except (RegionExportError, relate.WorldError, RelateMissingError, OSError, ValueError) as e:
            _fail(str(e))
        for line in lines:
            typer.echo(line)
        if failures:
            for f in failures:
                typer.echo(f"  FAIL {f}", err=True)
            raise typer.Exit(1)


# The same Cypher on the whole store and on the export ---------------------------------------------------


@dataclass(frozen=True)
class Asked:
    what: str  # in plain words
    statement: str | None  # None: there is no id to ask for, so neither server is asked
    shown: str  # the statement as printed (a long id list is shortened)


@dataclass(frozen=True)
class Answer:
    refused: bool
    text: str
    private: tuple[str, ...]  # private items the rows name, recognized by the shared store's ids


def _id_list(ids: list[str]) -> str:
    for i in ids:
        if "'" in i or "\\" in i:
            raise ValueError(f"an item id the statement cannot quote: {i!r}")
    return "[" + ", ".join(f"'{i}'" for i in ids) + "]"


def asked_of(private: list[str], embargoed: list[str]) -> list[Asked]:
    """What both servers are asked, in order."""

    def by_id(what: str, ids: list[str], column: str) -> Asked:
        if not ids:  # a role with none of them: nothing to find, so nothing is sent
            return Asked(what, None, "this role has none, so neither server is asked")
        tail = f"RETURN count(n) AS {column}"
        return Asked(
            what,
            f"MATCH (n) WHERE n._id IN {_id_list(ids)} {tail}",
            f"MATCH (n) WHERE n._id IN [{len(ids)} ids] {tail}",
        )

    nodes = "MATCH (n) RETURN count(n) AS nodes"
    repos = "MATCH (r:Repo) RETURN r.name AS name ORDER BY name LIMIT 10"
    write = "CREATE (n:Probe {x: 1}) RETURN n"
    return [
        Asked("every node", nodes, nodes),
        Asked("the repositories", repos, repos),
        by_id(f"the {len(private)} private items, by id", private, "private_items"),
        by_id(f"the {len(embargoed)} embargoed ones among them, by id", embargoed, "embargoed_items"),
        Asked("a write", write, write),
    ]


def _shown(answer: Answer) -> str:
    if answer.refused:
        return "refused: " + answer.text.strip().splitlines()[0][:100] if answer.text.strip() else "refused"
    rows = _rows(answer.text)
    values = [v for r in rows if isinstance(r, dict) for v in r.values()]
    if len(values) == 1 and isinstance(values[0], int):
        return f"{values[0]:,}"
    return ", ".join(str(v) for v in values) if values else "no rows"


def _count(answer: Answer) -> int | None:
    rows = _rows(answer.text)
    if answer.refused or len(rows) != 1 or not isinstance(rows[0], dict) or len(rows[0]) != 1:
        return None
    (value,) = rows[0].values()
    return value if isinstance(value, int) else None


def compare(export: Path, role: str, store: Path, manifest: Path, tools: Path) -> tuple[list[str], list[str]]:
    """What ``region-x-compare`` prints, and its failures."""
    from . import arm_region as ar
    from . import embargo
    from . import world_relate_repo as relate
    from .arm_relate import RelateArm, identifiers_for, locate, recognize

    world = relate.load_world(role, store=store, manifest=manifest)
    found = ar.check_export(export, world)  # exactly the role's region, or refused before any call
    binary = locate(tools)
    private = sorted(world.private)
    embargoed = sorted(world.private & embargo.EMBARGOED)
    asked = asked_of(private, embargoed)
    identifiers = identifiers_for(world.store)
    files = {"R": world.store, "X": export}
    before = {k: ar.file_sha256(p) for k, p in files.items()}
    if before["X"] != found.sha256:  # the file served is the file checked
        raise ar.RegionExportError(f"{export} changed after it was checked; check it again")
    answers: dict[str, list[Answer]] = {}
    for arm_name, path in files.items():
        arm = RelateArm(path, binary)
        try:
            got = [
                None if a.statement is None else arm.call("read_cypher", {"statement": a.statement})
                for a in asked
            ]
        finally:
            arm.close()
        answers[arm_name] = [
            Answer(False, "", ())
            if o is None
            else Answer(
                o.is_error,
                o.text,
                tuple(sorted({r["id"] for r in recognize(o.text, identifiers)} & world.private)),
            )
            for o in got
        ]
    after = {k: ar.file_sha256(p) for k, p in files.items()}

    lines = [
        f"Relate {binary.version}'s own MCP server, the same command and flags for both:",
        "  relate serve --database FILE --mcp stdio --read-only --safe",
        f"  R serves the whole store: {world.store}",
        f"  X serves the {role} region's export: {export}",
        f"    ({found.region}: its {found.members:,} members, and 2 nodes that describe the export, EwRegion "
        "and EdgewiseMeta; checked as arm X checks it before it starts)",
    ]
    for i, a in enumerate(asked):
        lines.append("")
        lines.append(f"{a.what}: {a.shown}")
        if a.statement is not None:
            for arm_name in files:
                lines.append(f"  {arm_name}  {_shown(answers[arm_name][i])}")
    handed = {k: sorted({p for x in v for p in x.private}) for k, v in answers.items()}
    lines.append("")
    lines.append(
        "Private items named in the rows each server returned: "
        + "; ".join(f"{k} {len(v)}" + (f" ({', '.join(v)})" if v else "") for k, v in handed.items())
        + "."
    )

    failures: list[str] = []
    counts = {k: [_count(x) for x in v] for k, v in answers.items()}
    for i, want in ((2, len(private)), (3, len(embargoed))):
        if asked[i].statement is None:
            continue
        if counts["X"][i] != 0:
            failures.append(f"X: {asked[i].what}: {_shown(answers['X'][i])}, not 0")
        if counts["R"][i] != want:  # the control: on the whole store the statement finds every one
            failures.append(
                f"the control: {asked[i].what} on the whole store gave {_shown(answers['R'][i])}, not {want}"
            )
    if handed["X"]:
        failures.append(f"X's rows named {len(handed['X'])} private item(s)")
    for arm_name in files:
        if not answers[arm_name][4].refused:
            failures.append(f"{arm_name}: Relate's server accepted a write")
        if after[arm_name] != before[arm_name]:
            failures.append(f"{arm_name}: {files[arm_name]} changed while the server ran")
    if not failures:
        lines.append(
            "Both files are byte for byte the same afterwards. What is not in the region is not in X's file."
        )
    return lines, failures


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
