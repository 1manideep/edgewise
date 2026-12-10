"""The snapshot of any repository: the relate world's snapshot, plus unmerged branches and release notes.

``make`` reads the raw fetch (``anyrepo/fetch.py``) with the relate world's pieces: the same
pseudonyms, scrubber, cuts, documents, commits, issues and tags (``relate_world/snapshot.py``). What it
adds, each with a cap the snapshot records along with whether the cap cut anything:

* The newest ``max_commits`` commits of the default branch (5,000 by default). A merge commit touches the
  paths it changed against its first parent, and "Merge pull request #123 from owner/branch" ties it to
  pull request 123 as a squash subject's "(#123)" does.
* The newest ``max_items`` issues and pull requests (3,000 by default).
* Unmerged branches: every branch at the pin, other than the default, whose head the pinned history
  does not hold. The ``max_branches`` most recently committed are kept (20 by default), each with its
  name (scrubbed like any text), its head, and its own commits (those the default branch does not hold),
  newest first, at most ``BRANCH_COMMITS`` of them.
* Each GitHub release's title and notes (scrubbed and cut like an issue's text), on the tag of the same
  name. Tags are kept when their commit is among the kept commits. The release line of a bare version
  tag (``v1.2.0``) is the repository's name.

A login that a merge commit's subject names ("from owner/branch") and that authored nothing here still
becomes a pseudonym in all text. The same raw fetch always makes the same snapshot, byte for byte.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from pydantic import Field

from ..relate_world import fetch as relate_fetch
from ..relate_world import snapshot as rs
from ..relate_world.snapshot import (
    ITEM_CHARS,
    TEXT_CHARS,
    Commit,
    RawCommit,
    SnapshotError,
    Source,
    Tag,
    _git,
    _Model,
    cut,
)
from . import fetch

FORMAT = "edgewise-github-snapshot/1"
MAX_COMMITS = 5000
MAX_BRANCHES = 20
BRANCH_COMMITS = 50

_MERGE_PULL = re.compile(r"^Merge pull request #(\d+) from ([A-Za-z0-9][A-Za-z0-9-]{0,38})/")


class Cap(_Model):
    """One cap: its limit (None when there is none), how many were found and how many kept, and
    whether it cut anything. ``found`` is None when only the cut is known (an API listing stopped at its
    page cap with more pages left)."""

    limit: int | None
    found: int | None
    kept: int
    cut: bool


class GitHubSource(Source):
    default_branch: str
    description: str
    authenticated: bool
    caps: dict[str, Cap]


class Release(Tag):
    """A tag, with the title, notes and prerelease flag of the GitHub release of the same name."""

    title: str | None = None
    body: str | None = None
    prerelease: bool | None = None


class Branch(_Model):
    name: str
    head: str
    at: str
    commits: tuple[str, ...]  # its own commits, newest first


class GitHubSnapshot(rs.Snapshot):
    source: GitHubSource
    tags: tuple[Release, ...]
    branches: tuple[Branch, ...] = ()
    branch_commits: tuple[Commit, ...] = Field(default=())


def load(path: str | Path) -> GitHubSnapshot:
    p = Path(path)
    if not p.is_file():
        raise SnapshotError(f"{p}: no snapshot here")
    data = json.loads(p.read_text(encoding="utf-8"))
    if data.get("format") != FORMAT:
        raise SnapshotError(f"{p}: expected the format {FORMAT}, found {data.get('format')!r}")
    return GitHubSnapshot.model_validate(data)


def dumps(snap: GitHubSnapshot) -> str:
    return rs.dumps(snap)


def _count(clone: Path, *revs: str) -> int:
    return int(_git(clone, "rev-list", "--count", *revs).strip())


def _newest_first(items: list[dict[str, Any]], limit: int) -> tuple[list[dict[str, Any]], bool]:
    """The first ``limit`` distinct items of a newest-first listing (a page read later can repeat an
    item that newer ones pushed down), and whether any was left over."""
    seen: set[int] = set()
    out = []
    for item in items:
        number = int(item["number"])
        if number not in seen:
            seen.add(number)
            out.append(item)
    return out[:limit], len(out) > limit


def make(
    raw: Path,
    repo: str,
    *,
    max_items: int = fetch.MAX_ITEMS,
    max_commits: int = MAX_COMMITS,
    max_branches: int = MAX_BRANCHES,
    branch_commits: int = BRANCH_COMMITS,
    as_of: str | None = None,
) -> GitHubSnapshot:
    """The snapshot of the raw fetch in ``raw``: ``raw/repo`` the clone, ``raw/pin.json`` the pin with the
    branch heads, ``raw/github`` the API pages. With ``as_of`` (an ISO time, say the pinned commit's
    date) the issues and pull requests are cut at that time first (``relate_world.snapshot.items_as_of``)."""
    clone, pinned = rs.open_raw(raw, repo)
    pin = rs.read_pin(raw)
    if "branches" not in pin:
        raise SnapshotError(f"{raw}/pin.json has no branch heads; fetch again")
    api = fetch.summary(raw)
    about = fetch.check_public(raw)
    listed, items_left = _newest_first(
        relate_fetch.load_pages(raw, "issues", command=fetch.COMMAND), max_items
    )
    if as_of is not None:
        listed = rs.items_as_of(listed, as_of)
    raw_items = sorted(listed, key=lambda i: int(i["number"]))
    raw_labels = relate_fetch.load_pages(raw, "labels", command=fetch.COMMAND)
    raw_releases = relate_fetch.load_pages(raw, "releases", command=fetch.COMMAND)

    commits = rs.read_commits(clone, pinned, limit=max_commits, merges=True)
    history = _count(clone, pinned)
    commit_set = {c.sha for c in commits}
    reachable = set(_git(clone, "rev-list", pinned).split())

    # Unmerged branches, most recently committed first.
    unmerged = []
    for name, head in pin["branches"].items():
        if head not in reachable:
            unmerged.append((rs.commit_time(clone, head), name, head))
    unmerged.sort(key=lambda b: (b[0], b[1]))
    unmerged.sort(key=lambda b: b[0], reverse=True)
    kept_branches = unmerged[:max_branches]
    own: dict[str, list[RawCommit]] = {}
    own_cut = False
    for _, name, head in kept_branches:
        mine = rs.read_commits(clone, head, limit=branch_commits, hide=[pinned])
        own[name] = mine[::-1]
        own_cut = own_cut or _count(clone, head, f"^{pinned}") > len(mine)
    branch_raw = {c.sha: c for mine in own.values() for c in mine}

    # People, with the logins merge subjects name (not the repository's owner: a branch of the
    # repository itself is merged "from owner/branch", and an organisation is no person).
    owner = repo.split("/")[0].lower()
    named = [
        (m.group(2), c.at)
        for c in commits
        if (m := _MERGE_PULL.match(c.message.partition("\n")[0])) and m.group(2).lower() != owner
    ]
    who = rs.identify(raw_items, [*commits, *branch_raw.values()], named=named)
    files, packages, docs = rs.documents(clone, pinned, who.scrub)

    merged = {int(i["number"]) for i in raw_items if i["kind"] == "pull" and i.get("merged_at")}
    pulls = {int(i["number"]) for i in raw_items if i["kind"] == "pull"}
    rows = rs.commit_rows(commits, who, pulls)
    for n, (c, row) in enumerate(zip(commits, rows, strict=True)):
        m = _MERGE_PULL.match(c.message.partition("\n")[0])
        if row.pull is None and m and int(m.group(1)) in merged:
            rows[n] = row.model_copy(update={"pull": int(m.group(1))})

    branches: list[Branch] = []
    names: set[str] = set()
    for at, name, head in kept_branches:
        shown = who.scrub(name)
        if shown in names:  # two names that differ only in a login's case
            continue
        names.add(shown)
        branches.append(Branch(name=shown, head=head, at=at, commits=tuple(c.sha for c in own[name])))
    held = {sha for b in branches for sha in b.commits}
    branch_rows = rs.commit_rows([branch_raw[s] for s in sorted(held)], who, ())

    line = repo.split("/")[1]
    tags = rs.releases(clone, pinned, commit_set, line=line, within=commit_set)
    all_tags = len(_git(clone, "tag", "--merged", pinned).split())
    notes = {str(r["tag"]): r for r in raw_releases if not r.get("draft")}
    releases = []
    for t in tags:
        r = notes.get(t.name)
        extra: dict[str, Any] = {}
        if r is not None:
            title = who.scrub(str(r["title"])).strip()
            extra = {
                "title": title or None,
                "body": cut(who.scrub(str(r["body"])), ITEM_CHARS) or None,
                "prerelease": bool(r["prerelease"]),
            }
        releases.append(Release(**t.model_dump(), **extra))
    attached = sum(1 for t in tags if t.name in notes)

    cuts = api["cut"]
    caps = {
        "items": Cap(limit=max_items, found=None, kept=len(raw_items), cut=items_left or cuts["issues"]),
        "releases": Cap(
            limit=fetch.RELEASE_PAGES * relate_fetch.PER_PAGE,
            found=None,
            kept=len(notes),
            cut=cuts["releases"],
        ),
        "release_notes": Cap(limit=None, found=len(notes), kept=attached, cut=attached < len(notes)),
        "commits": Cap(limit=max_commits, found=history, kept=len(commits), cut=history > len(commits)),
        "tags": Cap(limit=None, found=all_tags, kept=len(releases), cut=len(releases) < all_tags),
        "branches": Cap(
            limit=max_branches, found=len(unmerged), kept=len(branches), cut=len(branches) < len(unmerged)
        ),
        "branch_commits": Cap(limit=branch_commits, found=None, kept=len(branch_rows), cut=own_cut),
    }
    return GitHubSnapshot(
        format=FORMAT,
        source=GitHubSource(
            repo=repo,
            sha=pinned,
            committed_at=rs.commit_time(clone, pinned),
            fetched_at=str(api["fetched_at"]),
            api_calls=int(api["calls"]),
            api_items=dict(api["items"]),
            user_agent=str(api["user_agent"]),
            item_chars=ITEM_CHARS,
            text_chars=TEXT_CHARS,
            default_branch=str(pin.get("default_branch") or about.get("default_branch") or ""),
            description=who.scrub(str(about.get("description") or "")),
            authenticated=bool(api["authenticated"]),
            caps=caps,
        ),
        people=who.people,
        labels=rs.label_rows(raw_labels),
        files=files,
        packages=packages,
        commits=tuple(rows),
        tags=tuple(releases),
        docs=docs,
        items=tuple(rs.item_rows(raw_items, who, docs)),
        branches=tuple(sorted(branches, key=lambda b: b.name)),
        branch_commits=tuple(branch_rows),
    )
