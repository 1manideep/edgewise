"""The fetch: public reads only, polite, and pinned to one commit.

* ``git clone`` of the public repository gives the commits, the files each one touches, the tags, and
  the ADR and doc files.
* Unauthenticated GitHub REST gives the issues and pull requests (one endpoint lists both) and the
  labels. No sign-in, no token, nothing written anywhere. GitHub allows 60 unauthenticated calls an hour
  per address, so the fetch stops at ``max_calls`` (30 by default; about 13 are needed) and never
  spends the last ``reserve`` calls the address has left, which other tools on the same address may need.
  A reading of the calls left counts until GitHub's reset time for it passes, not after.
* The endpoints are the relate world's by default. Another world passes its own (``anyrepo/fetch.py``),
  each with an optional page cap: an endpoint stopped at its cap is finished and records that it was
  cut, and a later run with a higher cap carries on from the page after.
* Every request sends the generic User-Agent ``edgewise-world-builder`` and nothing that names a person.
* Each page is saved as it arrives, trimmed to the fields the snapshot reads, with the link to the next
  page, so a fetch cut short by the limit resumes where it stopped.

The raw folder holds GitHub logins (the snapshot step turns them into pseudonyms); it is git-ignored and
never committed.
"""

from __future__ import annotations

import http.client
import json
import re
import ssl
import subprocess
import urllib.error
import urllib.request
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPO = "relatedb/relate"
API = "https://api.github.com"
USER_AGENT = "edgewise-world-builder"
PER_PAGE = 100
MAX_CALLS = 30
RESERVE = 5
TIMEOUT = 60

_NEXT = re.compile(r'<([^>]+)>;\s*rel="next"')
_REPO_NAME = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_SHA = re.compile(r"^[0-9a-f]{40}$")


class FetchError(RuntimeError):
    """The fetch stopped. The message says why and whether a rerun resumes it."""


@dataclass(frozen=True)
class Response:
    status: int
    headers: dict[str, str]
    body: bytes


Get = Callable[[str], Response]


def now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


class Credential:
    """A GitHub token, held so that it never shows: its repr, str and format are a fixed word, so no log,
    exception message or traceback that prints one shows the token, and it cannot be pickled. Only
    ``http_get`` reads it, into the Authorization header of a request to the GitHub API."""

    __slots__ = ("_secret",)

    def __init__(self, secret: str) -> None:
        self._secret = secret

    def __repr__(self) -> str:
        return "Credential(hidden)"

    __str__ = __repr__

    def __format__(self, spec: str) -> str:
        return repr(self)

    def __reduce__(self) -> Any:
        raise TypeError("a credential is never pickled")

    def header(self) -> str:
        return "Bearer " + self._secret


def http_get(url: str, credential: Credential | None = None) -> Response:
    """One GET to the GitHub API, with the generic User-Agent, verified against certifi's CA bundle (a
    python.org Python on macOS has no system bundle). Unauthenticated unless a credential is given; then
    its token goes in the Authorization header and nowhere else. A failure to connect is a FetchError
    naming the url and the reason, raised without its cause, so no traceback shows the request (whose
    headers hold the token)."""
    if not url.startswith(f"{API}/"):
        raise FetchError(f"refusing to fetch {url}: only {API} is read")
    import certifi

    context = ssl.create_default_context(cafile=certifi.where())
    request = urllib.request.Request(  # noqa: S310 - the https API prefix is checked above
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    if credential is not None:
        # Unredirected: urllib copies a request's other headers to a redirect, to any host, but not this.
        request.add_unredirected_header("Authorization", credential.header())
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT, context=context) as resp:  # noqa: S310
            return Response(resp.status, {k.lower(): v for k, v in resp.headers.items()}, resp.read())
    except urllib.error.HTTPError as e:
        return Response(e.code, {k.lower(): v for k, v in e.headers.items()}, e.read())
    except (OSError, http.client.HTTPException) as e:
        reason = type(e).__name__ if credential is not None else str(e)
        raise FetchError(f"GET {url} failed: {reason}") from None


def _git(cwd: Path | None, *args: str) -> str:
    done = subprocess.run(  # noqa: S603 - git with fixed arguments and a checked repository name
        ["git", "-c", f"http.userAgent={USER_AGENT}", *args],  # noqa: S607 - git from PATH
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
    )
    if done.returncode != 0:
        raise FetchError(f"git {args[0]} failed: {done.stderr.strip() or done.stdout.strip()}")
    return done.stdout


def clone(repo: str, dest: Path, *, sha: str | None = None, url: str | None = None) -> str:
    """Clone (or refresh) the public repository into ``dest`` and return the pinned commit: ``sha`` when
    given, else the tip of the default branch. ``url`` is where to clone from: GitHub's public url for
    ``repo`` unless given (tests clone a local repository)."""
    if not _REPO_NAME.match(repo):
        raise FetchError(f"{repo!r} is not an owner/name repository")
    if sha is not None and not _SHA.match(sha):
        raise FetchError(f"{sha!r} is not a full commit sha")
    if (dest / ".git").is_dir():
        _git(dest, "fetch", "--quiet", "--tags", "origin")
    else:
        dest.parent.mkdir(parents=True, exist_ok=True)
        _git(None, "clone", "--quiet", url or f"https://github.com/{repo}.git", str(dest))
    pinned = sha or _git(dest, "rev-parse", "origin/HEAD").strip()
    _git(dest, "cat-file", "-e", f"{pinned}^{{commit}}")
    return pinned


def trim_issue(raw: dict[str, Any]) -> dict[str, Any]:
    """The fields of one issue or pull request the snapshot reads. Avatars, URLs, reactions and the
    rest are dropped here, before anything is saved."""
    user = raw.get("user") or {}
    pr = raw.get("pull_request")
    return {
        "number": int(raw["number"]),
        "kind": "pull" if pr is not None else "issue",
        "title": str(raw.get("title") or ""),
        "body": str(raw.get("body") or ""),
        "state": str(raw.get("state") or ""),
        "state_reason": raw.get("state_reason"),
        "draft": bool(raw.get("draft") or False),
        "created_at": raw.get("created_at"),
        "closed_at": raw.get("closed_at"),
        "merged_at": (pr or {}).get("merged_at"),
        "login": user.get("login"),
        "user_type": user.get("type"),
        "association": raw.get("author_association"),
        "labels": sorted(str(label["name"]) for label in raw.get("labels") or []),
    }


def trim_label(raw: dict[str, Any]) -> dict[str, Any]:
    return {"name": str(raw["name"]), "description": str(raw.get("description") or "")}


@dataclass(frozen=True)
class Endpoint:
    """One API listing: its name (its pages are saved as ``<name>-001.json`` and on), its first page,
    what to keep of each item, and at most how many pages to read (None: every page). ``single`` is an
    endpoint that answers one object, not a list; it is saved as a page of one item."""

    name: str
    first: str
    trim: Callable[[dict[str, Any]], dict[str, Any]]
    max_pages: int | None = None
    single: bool = False


def endpoints(repo: str) -> tuple[Endpoint, ...]:
    """The relate world's endpoints: the labels, and the issues and pull requests oldest first."""
    base = f"{API}/repos/{repo}"
    return (
        Endpoint("labels", f"{base}/labels?per_page={PER_PAGE}", trim_label),
        Endpoint(
            "issues",
            f"{base}/issues?state=all&sort=created&direction=asc&per_page={PER_PAGE}",
            trim_issue,
        ),
    )


_relate_endpoints = endpoints


class Fetcher:
    """Pages through the API endpoints into ``dest/github``, saving each page and the progress as it
    goes. ``state.json`` keeps every call made (url, status, calls left, time), across runs.

    ``endpoints`` are the relate world's unless given. ``authenticated`` says that ``get`` sends a
    token: the calls are then marked as such, and the calls a token has left are counted apart from the
    address's. The token itself never reaches the Fetcher."""

    def __init__(
        self,
        repo: str,
        dest: Path,
        *,
        get: Get = http_get,
        max_calls: int = MAX_CALLS,
        reserve: int = RESERVE,
        endpoints: Sequence[Endpoint] | None = None,
        authenticated: bool = False,
    ) -> None:
        if not _REPO_NAME.match(repo):
            raise FetchError(f"{repo!r} is not an owner/name repository")
        self.repo = repo
        self.dir = dest / "github"
        self.get = get
        self.max_calls = max_calls
        self.reserve = reserve
        self.endpoints = tuple(endpoints) if endpoints is not None else _relate_endpoints(repo)
        self.authenticated = authenticated
        self.state_path = self.dir / "state.json"
        self.state: dict[str, Any] = (
            json.loads(self.state_path.read_text(encoding="utf-8"))
            if self.state_path.is_file()
            else {"repo": repo, "user_agent": USER_AGENT, "calls": [], "endpoints": {}}
        )
        if self.state.get("repo") != repo:
            raise FetchError(f"{self.dir} holds a fetch of {self.state.get('repo')}, not {repo}")

    def _save(self) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(json.dumps(self.state, indent=1) + "\n", encoding="utf-8")

    def _call(self, url: str) -> Response:
        calls: list[dict[str, Any]] = self.state["calls"]
        if len(calls) >= self.max_calls:
            raise FetchError(
                f"stopped after {len(calls)} API calls (the cap is {self.max_calls}); "
                "rerun with a higher --max-calls to resume"
            )
        last = calls[-1] if calls else {}
        left, resets = last.get("remaining"), last.get("reset_at")
        # The last reading holds until its reset time, and only for the same kind of call: a token's
        # calls are counted apart from the address's unauthenticated ones.
        holds = (resets is None or str(resets) > now()) and bool(
            last.get("authenticated", False)
        ) == self.authenticated
        if left is not None and int(left) <= self.reserve and holds:
            kind = "authenticated" if self.authenticated else "unauthenticated"
            raise FetchError(
                f"the address has {left} {kind} calls left, the reserve is {self.reserve}; "
                f"rerun after {resets or 'the hour'} to resume"
            )
        resp = self.get(url)
        remaining = resp.headers.get("x-ratelimit-remaining")
        reset = resp.headers.get("x-ratelimit-reset")
        call: dict[str, Any] = {
            "url": url,
            "status": resp.status,
            "remaining": int(remaining) if remaining is not None else None,
            "reset_at": (
                datetime.fromtimestamp(int(reset), UTC).isoformat().replace("+00:00", "Z") if reset else None
            ),
            "at": now(),
        }
        if self.authenticated:
            call["authenticated"] = True
        calls.append(call)
        self._save()
        if resp.status in (403, 429) and call["remaining"] == 0:
            raise FetchError(
                f"GitHub's rate limit is spent (GET {url} answered {resp.status}); "
                f"rerun after {call['reset_at'] or 'the hour'} to resume"
            )
        if resp.status != 200:
            raise FetchError(f"GET {url} answered {resp.status}: {resp.body[:200].decode(errors='replace')}")
        return resp

    def run(self) -> dict[str, int]:
        """Fetch every endpoint to its last page or its page cap, resuming saved progress. Returns items
        per endpoint."""
        out: dict[str, int] = {}
        for ep in self.endpoints:
            progress = self.state["endpoints"].setdefault(
                ep.name, {"next": ep.first, "pages": 0, "items": 0, "started_at": now(), "finished_at": None}
            )
            if progress.get("cut") and (ep.max_pages is None or progress["pages"] < ep.max_pages):
                # Stopped at a lower cap before: carry on from the page after.
                progress.update(next=progress.pop("cut"), finished_at=None)
            while progress["next"]:
                if ep.max_pages is not None and progress["pages"] >= ep.max_pages:
                    progress.update(cut=progress["next"], next=None, finished_at=now())
                    self._save()
                    break
                resp = self._call(str(progress["next"]))
                rows = json.loads(resp.body)
                if ep.single and isinstance(rows, dict):
                    rows = [rows]
                if not isinstance(rows, list):
                    raise FetchError(f"{ep.name}: expected a list of items")
                page = progress["pages"] + 1
                path = self.dir / f"{ep.name}-{page:03d}.json"
                path.write_text(json.dumps([ep.trim(r) for r in rows], indent=1) + "\n", encoding="utf-8")
                found = None if ep.single else _NEXT.search(resp.headers.get("link", ""))
                progress.update(
                    pages=page, items=progress["items"] + len(rows), next=found and found.group(1)
                )
                if not progress["next"]:
                    progress["finished_at"] = now()
                self._save()
            out[ep.name] = int(progress["items"])
        return out


def load_pages(
    dest: Path, name: str, *, command: str = "edgewise world relate-fetch"
) -> list[dict[str, Any]]:
    """Every saved item of one endpoint, in page order. Fails if that endpoint's fetch is unfinished,
    naming the ``command`` that fetches it."""
    state_path = dest / "github" / "state.json"
    if not state_path.is_file():
        raise FetchError(f"{dest} has no GitHub fetch; run {command}")
    state = json.loads(state_path.read_text(encoding="utf-8"))
    progress = state["endpoints"].get(name)
    if progress is None or progress["next"]:
        raise FetchError(f"the {name} fetch in {dest} is unfinished; rerun {command}")
    items: list[dict[str, Any]] = []
    for page in range(1, int(progress["pages"]) + 1):
        items.extend(json.loads((dest / "github" / f"{name}-{page:03d}.json").read_text(encoding="utf-8")))
    return items


def api_summary(dest: Path) -> dict[str, Any]:
    """What the manifest records of the API fetch: calls made, items per endpoint, when it finished."""
    state = json.loads((dest / "github" / "state.json").read_text(encoding="utf-8"))
    finished = [str(p["finished_at"]) for p in state["endpoints"].values() if p.get("finished_at")]
    return {
        "user_agent": state["user_agent"],
        "calls": len(state["calls"]),
        "items": {name: int(p["items"]) for name, p in sorted(state["endpoints"].items())},
        "fetched_at": max(finished) if finished else None,
    }
