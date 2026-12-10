"""The fetch for any public repository: a pinned clone and a capped, resumable set of API pages.

* ``git clone`` of the public repository (``relate_world.fetch.clone``) gives the commits, the files, the
  tags and the branches. The pin (``raw/pin.json``) records the pinned commit, the default branch and the
  head of every other branch at that moment, so the snapshot reads the branches as they were when pinned.
* The GitHub REST API gives the repository itself (its description, and whether it is public), the
  labels, the issues and pull requests newest first, and the releases, through the relate world's
  ``Fetcher``: each page saved as it arrives, progress kept, the call cap and the reserve kept. The issues
  stop at ``max_items`` and the releases at ``RELEASE_PAGES`` pages, so an unauthenticated run (60 calls
  an hour per address) needs about 35 calls. A rerun with every page in place makes no request.
* A token in ``GITHUB_TOKEN`` or ``GH_TOKEN`` goes in the Authorization header of each API request and
  nowhere else: not in a url, a file, a message or the clone (``Credential`` keeps it out of every repr).
  The saved state records only that a call was authenticated.

The raw folder holds GitHub logins (the snapshot turns them into pseudonyms); it is never committed.
"""

from __future__ import annotations

import json
import math
import os
from collections.abc import Mapping
from functools import partial
from pathlib import Path
from typing import Any

from ..relate_world import fetch as base
from ..relate_world.fetch import Credential, Endpoint, Fetcher, FetchError, Get
from ..relate_world.snapshot import read_pin

CLONE_URL = "https://github.com/{repo}.git"  # tests point it at a local repository
COMMAND = "edgewise world github OWNER/NAME"  # what a message tells the reader to rerun
MAX_ITEMS = 3000
RELEASE_PAGES = 2
# Unauthenticated, GitHub allows an address 60 calls an hour: a world needs about 35 (1 for the
# repository, 1 or a few for the labels, 30 for 3,000 issues and pull requests, 2 for the releases).
MAX_CALLS = 50
RESERVE = 5
# A token allows 5,000 calls an hour.
MAX_CALLS_TOKEN = 1000
RESERVE_TOKEN = 100
TOKEN_VARIABLES = ("GITHUB_TOKEN", "GH_TOKEN")


def credential_from_env(env: Mapping[str, str] | None = None) -> Credential | None:
    """The token in ``GITHUB_TOKEN`` (else ``GH_TOKEN``), held as a Credential, or None."""
    env = os.environ if env is None else env
    for name in TOKEN_VARIABLES:
        value = env.get(name, "").strip()
        if value:
            return Credential(value)
    return None


def limits(authenticated: bool) -> tuple[int, int]:
    """The default call cap and reserve: sized for 60 calls an hour, or for a token's 5,000."""
    return (MAX_CALLS_TOKEN, RESERVE_TOKEN) if authenticated else (MAX_CALLS, RESERVE)


# What each page keeps ----------------------------------------------------------------------------------


def trim_repo(raw: dict[str, Any]) -> dict[str, Any]:
    return {
        "full_name": str(raw.get("full_name") or ""),
        "description": str(raw.get("description") or ""),
        "default_branch": str(raw.get("default_branch") or ""),
        "private": bool(raw.get("private", False)),
        "visibility": str(raw.get("visibility") or ("private" if raw.get("private") else "public")),
    }


def trim_release(raw: dict[str, Any]) -> dict[str, Any]:
    """A release's tag, title, notes and prerelease flag. A draft release is not public (only a token
    with push access sees one), so of a draft nothing but its tag and the flag is kept."""
    tag = str(raw.get("tag_name") or "")
    if raw.get("draft"):
        return {"tag": tag, "draft": True}
    return {
        "tag": tag,
        "title": str(raw.get("name") or ""),
        "body": str(raw.get("body") or ""),
        "prerelease": bool(raw.get("prerelease", False)),
        "draft": False,
    }


def endpoints(repo: str, *, max_items: int = MAX_ITEMS) -> tuple[Endpoint, ...]:
    """The repository, its labels, its issues and pull requests newest first (at most ``max_items``,
    read a page of 100 at a time) and its newest releases."""
    api = f"{base.API}/repos/{repo}"
    per = base.PER_PAGE
    return (
        Endpoint("repo", api, trim_repo, single=True),
        Endpoint("labels", f"{api}/labels?per_page={per}", base.trim_label),
        Endpoint(
            "issues",
            f"{api}/issues?state=all&sort=created&direction=desc&per_page={per}",
            base.trim_issue,
            max_pages=math.ceil(max_items / per),
        ),
        Endpoint("releases", f"{api}/releases?per_page={per}", trim_release, max_pages=RELEASE_PAGES),
    )


# The clone and the pin ----------------------------------------------------------------------------------


def _has_commit(clone: Path, sha: str) -> bool:
    try:
        base._git(clone, "cat-file", "-e", f"{sha}^{{commit}}")
    except FetchError:
        return False
    return True


def branch_heads(clone: Path) -> tuple[str, dict[str, str]]:
    """The default branch and every other branch of ``origin`` with its head, as the clone has them."""
    default = base._git(clone, "symbolic-ref", "--short", "refs/remotes/origin/HEAD").strip()
    default = default.removeprefix("origin/")
    heads: dict[str, str] = {}
    listing = base._git(clone, "for-each-ref", "refs/remotes/origin", "--format=%(refname)%00%(objectname)")
    for row in listing.splitlines():
        ref, _, sha = row.partition("\x00")
        name = ref.removeprefix("refs/remotes/origin/")
        if name not in {"HEAD", default}:
            heads[name] = sha
    return default, dict(sorted(heads.items()))


def write_pin(raw: Path, repo: str, sha: str, default_branch: str, branches: Mapping[str, str]) -> None:
    """The relate world's pin (repo, sha, pinned_at) with the default branch and the branch heads."""
    raw.mkdir(parents=True, exist_ok=True)
    body = {
        "repo": repo,
        "sha": sha,
        "pinned_at": base.now(),
        "default_branch": default_branch,
        "branches": dict(branches),
    }
    (raw / "pin.json").write_text(json.dumps(body, indent=1) + "\n", encoding="utf-8")


def clone_and_pin(repo: str, raw: Path, *, sha: str | None = None) -> tuple[str, bool]:
    """The pinned commit, and whether this call cloned or fetched for it. The kept pin is used when the
    clone holds it and no other ``sha`` is asked for: then nothing is fetched."""
    clone = raw / "repo"
    pin_path = raw / "pin.json"
    if pin_path.is_file():
        pin = read_pin(raw)
        kept = str(pin["sha"])
        if (
            pin.get("repo") == repo
            and "branches" in pin
            and sha in (None, kept)
            and (clone / ".git").is_dir()
            and _has_commit(clone, kept)
        ):
            return kept, False
    pinned = base.clone(repo, clone, sha=sha, url=CLONE_URL.format(repo=repo))
    default, heads = branch_heads(clone)
    write_pin(raw, repo, pinned, default, heads)
    return pinned, True


# The API ------------------------------------------------------------------------------------------------


def fetcher(
    repo: str,
    raw: Path,
    *,
    max_items: int = MAX_ITEMS,
    max_calls: int | None = None,
    reserve: int | None = None,
    credential: Credential | None = None,
    get: Get | None = None,
    only: tuple[str, ...] | None = None,
) -> Fetcher:
    """The relate world's Fetcher on this world's endpoints (``only`` some of them), unauthenticated
    unless a credential is given. ``get`` replaces the HTTP call (tests); it is then authenticated when a
    credential is given, as ``http_get`` with one would be."""
    authenticated = credential is not None
    calls, keep = limits(authenticated)
    if get is None:
        get = partial(base.http_get, credential=credential) if credential is not None else base.http_get
    eps = endpoints(repo, max_items=max_items)
    return Fetcher(
        repo,
        raw,
        get=get,
        max_calls=calls if max_calls is None else max_calls,
        reserve=keep if reserve is None else reserve,
        endpoints=tuple(ep for ep in eps if only is None or ep.name in only),
        authenticated=authenticated,
    )


def check_public(raw: Path) -> dict[str, Any]:
    """The repository as the API described it; a FetchError if it is not public."""
    repo = base.load_pages(raw, "repo", command=COMMAND)[0]
    if repo.get("private") or repo.get("visibility") not in (None, "public"):
        raise FetchError(f"{repo.get('full_name')} is not public; only public repositories are read")
    return repo


def state(raw: Path) -> dict[str, Any]:
    body: dict[str, Any] = json.loads((raw / "github" / "state.json").read_text(encoding="utf-8"))
    return body


def summary(raw: Path) -> dict[str, Any]:
    """The relate world's API summary, plus whether any call was authenticated and, per endpoint,
    whether it stopped at its page cap with more left."""
    body = base.api_summary(raw)
    st = state(raw)
    body["authenticated"] = any(bool(c.get("authenticated")) for c in st["calls"])
    body["cut"] = {name: bool(p.get("cut")) for name, p in sorted(st["endpoints"].items())}
    return body
