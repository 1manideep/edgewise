"""``edgewise world``: fetch, build, leak-check and time the relate world.

    edgewise world relate-fetch     clone and pin relatedb/relate, read its issues, pull requests and
                                    labels with unauthenticated public calls, write the snapshot
    edgewise world relate           build data/relate-repo.rl offline from the snapshot
    edgewise world relate-leaks     every tool under every role grant, against the planted items
    edgewise world relate-timing    open times, and find, walk and path latency

Only ``relate-fetch`` uses the network, and only when something is missing: a rerun with the clone,
the pinned commit and every API page in place makes no request at all.
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Annotated, NoReturn

import typer

RAW_DIR = Path(".relate-snapshot")


def _fail(message: str) -> NoReturn:
    typer.echo(message, err=True)
    raise typer.Exit(1)


def register(world_app: typer.Typer) -> None:
    from . import build as b

    @world_app.command("relate-fetch")
    def fetch_command(
        raw: Annotated[
            Path, typer.Option(help="Folder for the clone and the API pages (git-ignored).")
        ] = RAW_DIR,
        sha: Annotated[str | None, typer.Option(help="Pin this commit instead of the kept pin.")] = None,
        max_calls: Annotated[int, typer.Option(help="Stop after this many API calls in all.")] = 30,
        reserve: Annotated[int, typer.Option(help="Never spend the address's last calls.")] = 5,
        snapshot: Annotated[Path, typer.Option(help="The snapshot to write.")] = b.SNAPSHOT_FILE,
    ) -> None:
        """Fetch relatedb/relate with public reads only and write the pseudonymous snapshot."""
        from . import fetch
        from . import snapshot as snap_mod

        clone_dir = raw / "repo"
        pinned: str | None = None
        try:
            if sha is None and (raw / "pin.json").is_file():
                pinned = str(snap_mod.read_pin(raw)["sha"])
            if pinned is not None and (clone_dir / ".git").is_dir() and _has_commit(clone_dir, pinned):
                typer.echo(f"clone: {clone_dir} already holds the pinned commit {pinned[:12]}")
            else:
                pinned = fetch.clone(fetch.REPO, clone_dir, sha=sha or pinned)
                snap_mod.write_pin(raw, fetch.REPO, pinned)
                typer.echo(f"clone: {clone_dir} pinned at {pinned[:12]}")
            got = fetch.Fetcher(fetch.REPO, raw, max_calls=max_calls, reserve=reserve).run()
            summary = fetch.api_summary(raw)
            typer.echo(f"api: {summary['calls']} calls in all, items {got}, finished {summary['fetched_at']}")
            made = snap_mod.make(raw)
        except (fetch.FetchError, snap_mod.SnapshotError) as e:
            _fail(str(e))
        snapshot.parent.mkdir(parents=True, exist_ok=True)
        snapshot.write_text(snap_mod.dumps(made), encoding="utf-8")
        typer.echo(
            f"{snapshot}: {len(made.commits):,} commits, {len(made.items):,} issues and pull requests, "
            f"{len(made.docs):,} documents, {len(made.people)} people (pseudonyms)"
        )

    @world_app.command("relate")
    def relate_command(
        snapshot: Annotated[Path, typer.Option(help="The snapshot to build from.")] = b.SNAPSHOT_FILE,
        out: Annotated[Path, typer.Option(help="The .rl store to create.")] = b.STORE_FILE,
        scopes: Annotated[Path, typer.Option(help="The role grants' scope files.")] = b.SCOPES_DIR,
        manifest: Annotated[Path, typer.Option(help="Where to write the manifest.")] = b.MANIFEST_FILE,
        overwrite: Annotated[
            bool, typer.Option("--overwrite", help="Replace the store if it exists.")
        ] = False,
    ) -> None:
        """Build data/relate-repo.rl offline from the snapshot, with each role grant's region."""
        from . import snapshot as snap_mod

        if out.exists():
            if not overwrite:
                _fail(f"{out} exists; pass --overwrite to replace it")
            out.unlink()
        try:
            snap = snap_mod.load(snapshot)
            built = b.build(snap, out, scopes_dir=scopes, log=typer.echo)
        except (snap_mod.SnapshotError, b.BuildError) as e:
            _fail(str(e))
        body = b.manifest(built)
        b.write_manifest(body, manifest)
        c = body["counts"]
        typer.echo(
            f"{out}: {c['total_nodes']:,} nodes ({c['labels']} labels), {c['total_relationships']:,} "
            f"relationships ({c['relationship_types']} types), {built.size_bytes / 1e6:.1f} MB"
        )
        for check in built.regions:
            typer.echo(
                f"  {check.role}: region {check.region_id}, {check.members:,} members, "
                f"{len(check.planted)} planted items as designed "
                f"({check.careless_planted} without its exclude)"
            )
        typer.echo("  " + ", ".join(f"{k} {v:.1f} s" for k, v in built.seconds.items()))
        typer.echo(f"manifest: {manifest}")

    @world_app.command("relate-leaks")
    def leaks_command(
        store: Annotated[Path, typer.Option(help="The relate world store.")] = b.STORE_FILE,
        scopes: Annotated[Path, typer.Option(help="The role grants' scope files.")] = b.SCOPES_DIR,
        home: Annotated[
            Path | None,
            typer.Option(help="State folder for the sweep's grants (default: a new temp folder)."),
        ] = None,
        max_words: Annotated[
            int | None, typer.Option(help="Find at most this many single words per grant (default: all).")
        ] = None,
        max_seeds: Annotated[
            int | None, typer.Option(help="Walk from at most this many seeds per grant (default: all).")
        ] = None,
        max_pairs: Annotated[
            int | None,
            typer.Option(help="Path between at most this many frontier pairs per grant (default: all)."),
        ] = None,
        with_control: Annotated[
            bool, typer.Option("--control/--no-control", help="Also sweep the rules without their excludes.")
        ] = True,
        out: Annotated[Path | None, typer.Option("--json", help="Write the full report here.")] = None,
        summary: Annotated[
            Path | None,
            typer.Option(help="Write the block a README quotes here (Markdown), when the check passes."),
        ] = None,
        manifest: Annotated[
            Path, typer.Option(help="The world's manifest: the source and counts the summary states.")
        ] = b.MANIFEST_FILE,
    ) -> None:
        """Sweep every tool under every role grant; fail if any planted item outside a grant comes back."""
        import importlib.metadata
        import os
        import time
        from datetime import UTC, datetime

        from ..grants import Home
        from . import leaks

        if not store.is_file():
            _fail(f"{store}: no such store. Build it with: edgewise world relate")
        facts = None
        if summary is not None:
            if not manifest.is_file():
                _fail(f"{manifest}: no such manifest; the summary states the source and counts from it")
            facts = json.loads(manifest.read_text(encoding="utf-8"))
        ran_at = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        load_before = os.getloadavg()[0]
        t0 = time.perf_counter()
        with tempfile.TemporaryDirectory(prefix="edgewise-leaks-") as tmp:
            h = Home(home if home is not None else Path(tmp) / "home")
            try:
                sweeps = leaks.check(
                    store,
                    h,
                    scopes_dir=scopes,
                    max_words=max_words,
                    max_seeds=max_seeds,
                    max_pairs=max_pairs,
                    log=typer.echo,
                )
                loose = (
                    leaks.control(store, Path(tmp) / "control", scopes_dir=scopes, max_pairs=max_pairs)
                    if with_control
                    else []
                )
            except leaks.LeakCheckError as e:
                _fail(str(e))
        run = {
            "ran_at": ran_at,
            "seconds": round(time.perf_counter() - t0, 1),
            "load_average": f"{load_before:.0f} at the start, {os.getloadavg()[0]:.0f} at the end",
            "relate": importlib.metadata.version("relate-db"),
            "budget": {"max_words": max_words, "max_seeds": max_seeds, "max_pairs": max_pairs},
        }
        body = leaks.report(sweeps, control=loose, run=run)
        for row in body.get("control", []):
            typer.echo(
                f"control, {row['role']} without its exclude: {row['calls']:,} calls, "
                f"{len(row['planted_leaked'])} planted items leaked"
            )
        if out is not None:
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps(body, indent=2) + "\n", encoding="utf-8")
        bad = [sw for sw in sweeps if not sw.ok]
        for sw in bad:
            for leak in sw.leaks[:20]:
                typer.echo(
                    f"LEAK {leak.role} {leak.tool} {leak.item} in the {leak.where}: {leak.call}", err=True
                )
            if sw.missed:
                typer.echo(f"{sw.role}: the sweep never reached {sorted(sw.missed)}", err=True)
            if sw.unreached:
                typer.echo(f"{sw.role}: {len(sw.unreached)} seeds could not be returned again", err=True)
        if loose and not any(row["planted_leaked"] for row in body["control"]):
            _fail("the control found no leak: the sweep cannot tell a fenced grant from an open one")
        if bad:
            raise typer.Exit(1)
        typer.echo(
            leaks.headline(body, facts)
            if facts is not None
            else (f"no leaks: {body['totals']['calls']:,} calls under {len(sweeps)} grants")
        )
        if summary is not None and facts is not None:
            regions = facts.get("regions", {})
            for sw in sweeps:
                stated = regions.get(sw.role, {})
                if (stated.get("region"), stated.get("members")) != (sw.region_id, sw.members):
                    _fail(
                        f"{manifest} does not describe {store}: its {sw.role} region is "
                        f"{stated.get('region')} with {stated.get('members')} members, the store's is "
                        f"{sw.region_id} with {sw.members}"
                    )
            summary.parent.mkdir(parents=True, exist_ok=True)
            summary.write_text(leaks.markdown(body, facts), encoding="utf-8")
            typer.echo(f"summary: {summary}")

    @world_app.command("relate-timing")
    def timing_command(
        store: Annotated[Path, typer.Option(help="The relate world store.")] = b.STORE_FILE,
        scope: Annotated[Path, typer.Option(help="The grant to time under.")] = b.SCOPES_DIR
        / "contributor.toml",
        samples: Annotated[int, typer.Option(help="Sampled nodes (one question each).")] = 100,
        seed: Annotated[int, typer.Option(help="Sample seed.")] = 7,
        out: Annotated[Path | None, typer.Option("--json", help="Write the numbers here.")] = None,
    ) -> None:
        """Python open times, and find, walk and path latency (median and p95) at this world's size."""
        from ..grants import Home
        from . import timing

        if not store.is_file():
            _fail(f"{store}: no such store. Build it with: edgewise world relate")
        with tempfile.TemporaryDirectory(prefix="edgewise-timing-") as tmp:
            t = timing.measure(store, scope, Home(Path(tmp) / "home"), samples=samples, seed=seed)
        body = t.record()
        typer.echo(f"{store}: {t.store_bytes / 1e6:.1f} MB, {t.role} region {t.members:,} members")
        for name in ("store_open", "walker_open", "find", "walk", "path"):
            row = body[name]
            typer.echo(f"  {name}: median {row['median_ms']} ms, p95 {row['p95_ms']} ms (n={row['n']})")
        typer.echo(f"  load average {body['load_average']}")
        if out is not None:
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps(body, indent=2) + "\n", encoding="utf-8")


def _has_commit(clone_dir: Path, sha: str) -> bool:
    from .fetch import FetchError, _git

    try:
        _git(clone_dir, "cat-file", "-e", f"{sha}^{{commit}}")
    except FetchError:
        return False
    return True
