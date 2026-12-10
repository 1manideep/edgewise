"""``edgewise world github OWNER/NAME``: any public GitHub repository as a store with role grants.

One command, in five steps, each saying what it did and how long it took:

    repo      the API's description of the repository; a repository that is not public is refused
    clone     a clone pinned at the default branch's tip (or ``--sha``), with every branch's head
    api       labels, issues and pull requests newest first, releases: capped, saved page by page
    snapshot  the pseudonymous snapshot (``snapshot.json``), every cap and whether it cut
    build     the store, each role's scope file and region, the checks, the manifest; then one grant
              per role, with the line that serves it to Claude Code

A rerun with everything in place makes no request, and skips the build when the store was built from
the same snapshot. A fetch the rate limit stops exits 1 and says when a rerun resumes it.
"""

from __future__ import annotations

import json
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated, NoReturn

import typer

from . import fetch as f
from . import snapshot as s


def _fail(message: str) -> NoReturn:
    typer.echo(message, err=True)
    raise typer.Exit(1)


@contextmanager
def _timed(seconds: dict[str, float], phase: str) -> Iterator[None]:
    t = time.perf_counter()
    try:
        yield
    finally:
        seconds[phase] = seconds.get(phase, 0.0) + time.perf_counter() - t


def _n(count: int, one: str, many: str | None = None) -> str:
    return f"{count:,} {one if count == 1 else many or one + 's'}"


def _cap(cap: s.Cap, what: str) -> str:
    if cap.cut and cap.found is not None:
        return f"{cap.kept:,} {what} (the newest of {cap.found:,})"
    if cap.cut:
        return f"{cap.kept:,} {what} (cut at {cap.limit:,})" if cap.limit else f"{cap.kept:,} {what} (cut)"
    return f"{cap.kept:,} {what}"


def register(world_app: typer.Typer) -> None:
    @world_app.command("github")
    def github_command(
        repo: Annotated[str, typer.Argument(help="The public repository, as OWNER/NAME.")],
        dir: Annotated[
            Path | None, typer.Option("--dir", help="The world folder (default worlds/OWNER/NAME).")
        ] = None,
        max_items: Annotated[
            int, typer.Option(min=1, help="Read at most this many issues and pull requests, newest first.")
        ] = f.MAX_ITEMS,
        max_commits: Annotated[
            int,
            typer.Option(min=1, help="Keep at most this many commits of the default branch, newest first."),
        ] = s.MAX_COMMITS,
        max_branches: Annotated[
            int, typer.Option(min=0, help="Keep at most this many unmerged branches, most recent first.")
        ] = s.MAX_BRANCHES,
        max_calls: Annotated[
            int | None,
            typer.Option(
                min=1,
                help=f"Stop after this many API calls in all (default {f.MAX_CALLS}, "
                f"{f.MAX_CALLS_TOKEN} with a token).",
            ),
        ] = None,
        reserve: Annotated[
            int | None,
            typer.Option(
                min=0,
                help=f"Never spend the address's last calls (default {f.RESERVE}, "
                f"{f.RESERVE_TOKEN} with a token).",
            ),
        ] = None,
        sha: Annotated[
            str | None, typer.Option(help="Pin this commit instead of the default branch's tip.")
        ] = None,
        overwrite: Annotated[
            bool, typer.Option("--overwrite", help="Replace a store built from another snapshot.")
        ] = False,
        no_grants: Annotated[
            bool, typer.Option("--no-grants", help="Build the store; issue no grant.")
        ] = False,
        home: Annotated[
            Path | None, typer.Option("--home", help="State folder (default $EDGEWISE_HOME or ./.edgewise).")
        ] = None,
        ttl: Annotated[str, typer.Option(help="Each grant's time to live, like 8h.")] = "8h",
    ) -> None:
        """Turn a public GitHub repository into a store with a grant for each role, written from its data."""
        from ..cli import parse_ttl
        from ..grants import GrantError, Home
        from ..region import RegionError
        from ..relate_world.build import BuildError
        from ..relate_world.fetch import FetchError
        from ..relate_world.snapshot import SnapshotError
        from ..schema import Schema
        from ..scope import ScopeError
        from ..store import StoreError
        from . import build as b
        from . import grants as g
        from .world import WorldDir, WorldError, check_repo

        try:
            check_repo(repo)
            ttl_seconds = parse_ttl(ttl)
        except (WorldError, typer.BadParameter) as e:
            _fail(str(e))
        wd = WorldDir(dir) if dir is not None else WorldDir.for_repo(repo)
        credential = f.credential_from_env()
        calls, keep = f.limits(credential is not None)
        calls = calls if max_calls is None else max_calls
        keep = keep if reserve is None else reserve
        who = "with a token" if credential is not None else "unauthenticated"
        typer.echo(f"github: {repo} into {wd.root} ({who}, at most {calls} API calls, reserve {keep})")
        seconds: dict[str, float] = {}
        t0 = time.perf_counter()

        def api(only: tuple[str, ...]) -> dict[str, int]:
            return f.fetcher(
                repo,
                wd.raw,
                max_items=max_items,
                max_calls=calls,
                reserve=keep,
                credential=credential,
                only=only,
            ).run()

        try:
            with _timed(seconds, "api"):
                api(("repo",))
                about = f.check_public(wd.raw)
            typer.echo(f"repo: public, default branch {about['default_branch']} ({seconds['api']:.1f} s)")
            with _timed(seconds, "clone"):
                pinned, fetched = f.clone_and_pin(repo, wd.raw, sha=sha)
            done = "pinned" if fetched else "already holds the pinned commit"
            typer.echo(f"clone: {wd.clone} {done} {pinned[:12]} ({seconds['clone']:.1f} s)")
            t = time.perf_counter()
            with _timed(seconds, "api"):
                got = api(("labels", "issues", "releases"))
            summary = f.summary(wd.raw)
            typer.echo(
                f"api: {summary['calls']} calls in all, {got['issues']:,} issues and pull requests, "
                f"{got['labels']:,} labels, {got['releases']:,} releases ({time.perf_counter() - t:.1f} s)"
            )
            with _timed(seconds, "snapshot"):
                snap = s.make(
                    wd.raw, repo, max_items=max_items, max_commits=max_commits, max_branches=max_branches
                )
                text = s.dumps(snap)
        except (FetchError, SnapshotError) as e:
            _fail(str(e))
        caps = snap.source.caps
        typer.echo(
            f"snapshot: {_cap(caps['commits'], 'commits')}, "
            f"{_cap(caps['items'], 'issues and pull requests')}, "
            f"{len(snap.docs):,} documents, {_cap(caps['branches'], 'unmerged branches')}, "
            f"{_n(len(snap.tags), 'release')}, {_n(len(snap.people), 'person', 'people')} (pseudonyms) "
            f"({seconds['snapshot']:.1f} s)"
        )

        digest = b.snapshot_digest(text)
        schema = Schema.load(b.SCHEMA_FILE)
        try:
            body = json.loads(wd.manifest.read_text(encoding="utf-8"))
        except (OSError, ValueError):  # none yet, or unreadable: not built from this snapshot
            body = {}
        if not isinstance(body, dict):
            body = {}
        if b.built_from(wd, body, digest, schema):
            typer.echo(f"store: {wd.store} was built from this snapshot; nothing to build")
        else:
            if wd.store.exists() and not overwrite:
                _fail(f"{wd.store} was built from another snapshot; pass --overwrite to replace it")
            wd.snapshot.write_text(text, encoding="utf-8")
            try:
                built = b.build(snap, wd, schema=schema, log=lambda line: typer.echo(f"  {line}"))
            except (BuildError, g.RuleError, ScopeError, RegionError, StoreError) as e:
                _fail(str(e))
            seconds.update({k: v for k, v in built.seconds.items() if k != "total"})
            seconds["total"] = time.perf_counter() - t0
            body = b.manifest(built, snapshot=digest, seconds=seconds)
            wd.manifest.write_text(json.dumps(body, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            c = body["counts"]
            typer.echo(
                f"store: {wd.store}, {c['total_nodes']:,} nodes ({c['labels']} labels), "
                f"{c['total_relationships']:,} relationships ({c['relationship_types']} types), "
                f"{built.size_bytes / 1e6:.1f} MB"
            )
            fence = built.rules.fence
            typer.echo(
                f"fence: {_n(len(fence.security), 'security label')}, "
                f"{_n(len(fence.drafts), 'open draft pull request')}, "
                f"{_n(len(fence.branches), 'unmerged branch', 'unmerged branches')}"
            )
            for r in built.roles:
                out = ", ".join(f"{n:,} {label}" for label, n in r.kept_out.items()) or "nothing"
                typer.echo(f"  {r.role}: region {r.region_id}, {r.members:,} members; kept out: {out}")
            typer.echo(f"manifest: {wd.manifest}")

        if not no_grants:
            h = Home(home)
            try:
                issued = g.issue(h, wd, repo, ttl_seconds=ttl_seconds)
            except (GrantError, ScopeError, StoreError, RegionError, OSError) as e:
                _fail(str(e))
            for i in issued:
                typer.echo(f"grant {i.role}: {i.path}")
                typer.echo(f"  {g.mcp_line(i, wd.store, h)}")
        typer.echo(f"total {time.perf_counter() - t0:.1f} s")
