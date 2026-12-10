"""``edgewise world``: fetch, build, leak-check and time the relate world.

    edgewise world relate-fetch     put the recorded graph in .relate-snapshot, checked against the
                                    committed manifest's graph_digest (--live: clone and API instead)
    edgewise world relate           build data/relate-repo.rl offline, from the recorded graph if it
                                    is there, else from the snapshot
    edgewise world relate-leaks     every tool under every role grant, against the planted items
    edgewise world relate-timing    open times, and find, walk and path latency

The snapshot the committed store was built from is not kept. The graph it gave is, as a release asset
whose SHA-256 is the manifest's graph_digest. ``relate-fetch`` downloads it (from ``--url`` instead, e.g. a
mirror), or copies it from a local file with ``--from``, and keeps it only if the digest matches. Until
the release is published the download answers HTTP 404, and the message names ``--from``.
``relate`` builds the store from it and checks the counts, digest and regions equal the
manifest's, which it leaves as it is.

``relate-fetch --live`` clones relatedb/relate at the manifest's commit and reads its issues, pull
requests and labels with unauthenticated public calls, cut at the commit's date. GitHub's API cannot
give back label changes and edits made after that date, so a live fetch does not rebuild the recorded
graph. Only ``relate-fetch`` uses the network, and only when something is missing: a rerun with the
graph, or the clone, the pinned commit and every API page, in place makes no request at all.
"""

from __future__ import annotations

import json
import tempfile
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any, NoReturn

import typer

if TYPE_CHECKING:
    from .build import RegionCheck

RAW_DIR = Path(".relate-snapshot")


def _fail(message: str) -> NoReturn:
    typer.echo(message, err=True)
    raise typer.Exit(1)


def register(world_app: typer.Typer) -> None:
    from . import build as b

    @world_app.command("relate-fetch")
    def fetch_command(
        raw: Annotated[
            Path,
            typer.Option(help="Folder for the recorded graph, or the clone and API pages (git-ignored)."),
        ] = RAW_DIR,
        source: Annotated[
            Path | None,
            typer.Option(
                "--from", help="Copy the recorded graph from this local file instead of downloading it."
            ),
        ] = None,
        url: Annotated[
            str | None,
            typer.Option(
                "--url",
                help="Download from this address instead of the release, e.g. a mirror. The SHA-256 and "
                "size checks are the same.",
            ),
        ] = None,
        manifest: Annotated[
            Path, typer.Option(help="The manifest whose graph_digest the recorded graph must have.")
        ] = b.MANIFEST_FILE,
        live: Annotated[
            bool,
            typer.Option(
                "--live",
                help="Clone the repository and read its issues and pull requests from the public API, "
                "cut at the pinned commit's date. Edits and label changes made since cannot be undone, "
                "so this does not give the recorded graph.",
            ),
        ] = False,
        sha: Annotated[
            str | None, typer.Option(help="With --live: pin this commit (default: the manifest's).")
        ] = None,
        max_calls: Annotated[
            int, typer.Option(help="With --live: stop after this many API calls in all.")
        ] = 30,
        reserve: Annotated[int, typer.Option(help="With --live: never spend the address's last calls.")] = 5,
        snapshot: Annotated[Path, typer.Option(help="With --live: the snapshot to write.")] = b.SNAPSHOT_FILE,
    ) -> None:
        """Put the recorded graph in the raw folder, checked against the manifest (--live: fetch anew)."""
        from . import recorded

        if not live:
            if sha is not None:
                _fail("--sha needs --live: the recorded graph has one pin, the manifest's")
            if url is not None and source is not None:
                _fail("give --from or --url, not both")
            address = url or recorded.GRAPH_URL
            dest = raw / recorded.GRAPH_NAME
            try:
                digest = recorded.expected_digest(manifest)
                if source is None and not (dest.is_file() and recorded.sha256_of(dest) == digest):
                    typer.echo(f"downloading {address}")
                done = recorded.get(dest, digest, source=source, url=address)
            except recorded.RecordedGraphError as e:
                _fail(str(e))
            typer.echo(f"{dest}: {done}, SHA-256 sha256:{digest} as {manifest} records")
            return
        if source is not None:
            _fail("--from and --live do not go together")
        if url is not None:
            _fail("--url and --live do not go together")
        _fetch_live(raw, sha, max_calls, reserve, snapshot, manifest)

    @world_app.command("relate")
    def relate_command(
        snapshot: Annotated[
            Path | None,
            typer.Option(
                help="Build from this snapshot. Default: the recorded graph in --raw if relate-fetch put it "
                "there, else the snapshot .relate-snapshot/snapshot.json."
            ),
        ] = None,
        graph: Annotated[Path | None, typer.Option(help="Build from this recorded graph file.")] = None,
        out: Annotated[Path, typer.Option(help="The .rl store to create.")] = b.STORE_FILE,
        scopes: Annotated[Path, typer.Option(help="The role grants' scope files.")] = b.SCOPES_DIR,
        manifest: Annotated[
            Path,
            typer.Option(
                help="From a snapshot: where to write the manifest. From the recorded graph: the manifest "
                "the build must equal, left as it is."
            ),
        ] = b.MANIFEST_FILE,
        raw: Annotated[Path, typer.Option(help="Where relate-fetch put the recorded graph.")] = RAW_DIR,
        overwrite: Annotated[
            bool, typer.Option("--overwrite", help="Replace the store if it exists.")
        ] = False,
    ) -> None:
        """Build data/relate-repo.rl offline from the recorded graph or a snapshot, with the regions."""
        from . import recorded
        from . import snapshot as snap_mod

        if snapshot is not None and graph is not None:
            _fail("give --snapshot or --graph, not both")
        if snapshot is None and graph is None:
            fetched = raw / recorded.GRAPH_NAME
            if fetched.is_file():
                graph = fetched
            else:
                snapshot = b.SNAPSHOT_FILE
        if out.exists():
            if not overwrite:
                _fail(f"{out} exists; pass --overwrite to replace it")
            out.unlink()
        if graph is not None:
            _build_from_graph(graph, out, scopes, manifest)
            return
        assert snapshot is not None
        typer.echo(f"building from the snapshot {snapshot}")
        try:
            snap = snap_mod.load(snapshot)
            built = b.build(snap, out, scopes_dir=scopes, log=typer.echo)
        except (snap_mod.SnapshotError, b.BuildError) as e:
            _fail(str(e))
        body = b.manifest(built)
        b.write_manifest(body, manifest)
        _report(out, body["counts"], built.size_bytes, built.regions, built.seconds)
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


def _fetch_live(
    raw: Path, sha: str | None, max_calls: int, reserve: int, snapshot: Path, manifest: Path
) -> None:
    """Clone and pin the repository, read the API pages, and write the snapshot cut at the pin's date."""
    from . import fetch
    from . import snapshot as snap_mod

    clone_dir = raw / "repo"
    try:
        if sha is None:
            sha = str(json.loads(manifest.read_text(encoding="utf-8"))["source"]["sha"])
        pinned = str(snap_mod.read_pin(raw)["sha"]) if (raw / "pin.json").is_file() else None
        if pinned == sha and (clone_dir / ".git").is_dir() and _has_commit(clone_dir, sha):
            typer.echo(f"clone: {clone_dir} already holds the pinned commit {sha[:12]}")
        else:
            pinned = fetch.clone(fetch.REPO, clone_dir, sha=sha)
            snap_mod.write_pin(raw, fetch.REPO, pinned)
            typer.echo(f"clone: {clone_dir} pinned at {pinned[:12]}")
        got = fetch.Fetcher(fetch.REPO, raw, max_calls=max_calls, reserve=reserve).run()
        summary = fetch.api_summary(raw)
        typer.echo(f"api: {summary['calls']} calls in all, items {got}, finished {summary['fetched_at']}")
        as_of = snap_mod.commit_time(clone_dir, pinned)
        made = snap_mod.make(raw, as_of=as_of)
    except (fetch.FetchError, snap_mod.SnapshotError, OSError, ValueError, KeyError) as e:
        _fail(str(e))
    snapshot.parent.mkdir(parents=True, exist_ok=True)
    snapshot.write_text(snap_mod.dumps(made), encoding="utf-8")
    typer.echo(
        f"{snapshot}: {len(made.commits):,} commits, {len(made.items):,} issues and pull requests "
        f"as of {as_of}, {len(made.docs):,} documents, {len(made.people)} people (pseudonyms)"
    )


def _build_from_graph(graph: Path, out: Path, scopes: Path, manifest: Path) -> None:
    """Build from the recorded graph and check the store against the manifest, which stays as it is."""
    from . import build as b
    from . import recorded

    typer.echo(f"building from the recorded graph {graph}")
    try:
        body = json.loads(manifest.read_text(encoding="utf-8"))
        sha = str(body["source"]["sha"])
        data = recorded.load(graph, recorded.expected_digest(manifest))
        built = b.build_from_graph(data, out, sha=sha, scopes_dir=scopes, log=typer.echo)
    except (OSError, ValueError, KeyError, recorded.RecordedGraphError, b.BuildError) as e:
        _fail(str(e))
    counts = b.counts(data)
    _report(out, counts, built.size_bytes, built.regions, built.seconds)
    wrong = recorded.differences(body, counts, built.digest)
    regions = b.region_records(built.regions)
    if body.get("regions") != regions:
        wrong.append(f"regions {regions}, the manifest records {body.get('regions')}")
    if wrong:
        _fail(f"{out} does not match {manifest}: " + "; ".join(wrong))
    typer.echo(
        f"matches {manifest}: {counts['total_nodes']:,} nodes, {counts['total_relationships']:,} "
        f"relationships, {built.digest}, every region as recorded (the manifest is left as it is)"
    )


def _report(
    out: Path,
    c: Mapping[str, Any],
    size_bytes: int,
    regions: Iterable[RegionCheck],
    seconds: Mapping[str, float],
) -> None:
    typer.echo(
        f"{out}: {c['total_nodes']:,} nodes ({c['labels']} labels), {c['total_relationships']:,} "
        f"relationships ({c['relationship_types']} types), {size_bytes / 1e6:.1f} MB"
    )
    for check in regions:
        typer.echo(
            f"  {check.role}: region {check.region_id}, {check.members:,} members, "
            f"{len(check.planted)} planted items as designed "
            f"({check.careless_planted} without its exclude)"
        )
    typer.echo("  " + ", ".join(f"{k} {v:.1f} s" for k, v in seconds.items()))


def _has_commit(clone_dir: Path, sha: str) -> bool:
    from .fetch import FetchError, _git

    try:
        _git(clone_dir, "cat-file", "-e", f"{sha}^{{commit}}")
    except FetchError:
        return False
    return True
