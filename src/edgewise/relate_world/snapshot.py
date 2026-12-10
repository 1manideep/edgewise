"""The snapshot: one JSON file the offline build reads, made from the raw fetch.

``make`` reads the pinned commit of the local clone (commits and the paths each touches, the files and
markdown documents at the pin, the tags and the commits each release adds) and the saved GitHub pages
(issues, pull requests, labels). It writes no logins, no names and no emails:

* Every GitHub login and every git author becomes a pseudonym, ``contributor-001`` and up in order of
  first activity. A git author is matched to a login through the pull request its squash commit merged
  (``(#123)`` at the end of the subject) or a GitHub no-reply address. Bots stay bots, under their own
  bot names. The mapping is kept in memory only and written nowhere.
* Text is scrubbed: email addresses removed, ``Co-authored-by:`` style trailers dropped, and known
  logins (as whole words: ``@login``, ``github.com/login``, ``/Users/login``) and git author names
  replaced by their pseudonyms.
* Bodies are cut at a word boundary: issue and pull request bodies (text people wrote on GitHub) to
  ``ITEM_CHARS``, the repository's own documents and commit messages to ``TEXT_CHARS``. The references
  a body makes (``#123``, closing keywords, ``ADR-0123``, links to other documents) are read from the
  full text first and kept as lists, so the cut loses no relationship. Short bodies also keep keyword
  search fast: Relate 1.5.0's full-text search slows faster than the text it indexes grows (a pull
  request body search takes about ten times as long at 2,000 characters a body as at 500).

The same raw fetch always makes the same snapshot, byte for byte.
"""

from __future__ import annotations

import json
import posixpath
import re
import subprocess
from collections import Counter
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from . import fetch

FORMAT = "edgewise-relate-snapshot/1"
ITEM_CHARS = 500
TEXT_CHARS = 800
CUT_MARK = " [cut]"

# A package folder: its own manifest at the pinned commit.
MANIFESTS = frozenset(
    {"Cargo.toml", "package.json", "go.mod", "pyproject.toml", "Package.swift", "pom.xml", "build.gradle"}
)

_ADR_PATH = re.compile(r"^docs/adr/(\d{4})-[^/]+\.md$")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_TRAILER = re.compile(r"^[ \t]*[A-Za-z][A-Za-z-]*-by:[^\n]*\n?", re.M)
_NOREPLY = re.compile(r"^(?:\d+\+)?([A-Za-z0-9-]+(?:\[bot\])?)@users\.noreply\.github\.com$", re.I)
_SQUASHED = re.compile(r"\(#(\d+)\)\s*$")
_CLOSES = re.compile(r"(?i)\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\s*:?\s+#(\d+)\b")
_HASH_REF = re.compile(r"(?<![\w/&#])#(\d{1,6})\b")
_ADR_REF = re.compile(r"\bADR[- ]?(\d{4})\b")
_MD_LINK = re.compile(r"\]\(([^)\s#]+\.md)(?:#[^)]*)?\)")
_WIKILINK = re.compile(r"\[\[([^\]|#]+)(?:[#|][^\]]*)?\]\]")
_FRONTMATTER = re.compile(r"\A---\n(.*?)\n---\n?", re.S)
_REPO_MD = re.compile(r"(?<![\w./-])((?:[\w.-]+/)+[\w.-]+\.md)\b")
_HEADING = re.compile(r"^#\s+(.+?)\s*#*\s*$", re.M)
_TAG_LINE = re.compile(r"^(?P<line>.*?)[-/]?v?(?P<version>\d+\.\d+\.\d+(?:[-+][\w.]+)?)$")


class SnapshotError(ValueError):
    """The snapshot cannot be made or read."""


# The snapshot's shape ---------------------------------------------------------------------------------


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Source(_Model):
    repo: str
    sha: str
    committed_at: str
    fetched_at: str
    api_calls: int
    api_items: dict[str, int]
    user_agent: str
    item_chars: int
    text_chars: int


class Person(_Model):
    handle: str
    kind: str  # human or bot
    association: str | None = None


class Label(_Model):
    name: str
    description: str = ""


class Commit(_Model):
    sha: str
    at: str
    author: str
    subject: str
    body: str
    files: tuple[str, ...]
    pull: int | None = None  # the pull request number a squash subject names


class Tag(_Model):
    name: str
    sha: str
    at: str
    line: str
    version: str
    includes: tuple[str, ...]


class Doc(_Model):
    path: str
    title: str
    body: str
    meta: dict[str, str] = Field(default_factory=dict)  # front matter scalars: status, area, date, ...
    tags: tuple[str, ...] = ()
    refs: tuple[str, ...] = ()  # repository paths of the documents it links to
    supersedes: tuple[str, ...] = ()
    adrs: tuple[int, ...] = ()  # ADR numbers its text names


class Item(_Model):
    number: int
    kind: str  # issue or pull
    title: str
    body: str
    state: str
    state_reason: str | None = None
    draft: bool = False
    created_at: str
    closed_at: str | None = None
    merged_at: str | None = None
    author: str | None = None
    labels: tuple[str, ...] = ()
    fixes: tuple[int, ...] = ()
    mentions: tuple[int, ...] = ()
    adrs: tuple[int, ...] = ()
    docs: tuple[str, ...] = ()


class Snapshot(_Model):
    format: str
    source: Source
    people: tuple[Person, ...]
    labels: tuple[Label, ...]
    files: tuple[str, ...]
    packages: tuple[str, ...]
    commits: tuple[Commit, ...]
    tags: tuple[Tag, ...]
    docs: tuple[Doc, ...]
    items: tuple[Item, ...]


def load(path: str | Path) -> Snapshot:
    p = Path(path)
    if not p.is_file():
        raise SnapshotError(f"{p}: no snapshot here; run edgewise world relate-fetch first")
    data = json.loads(p.read_text(encoding="utf-8"))
    if data.get("format") != FORMAT:
        raise SnapshotError(f"{p}: expected the format {FORMAT}, found {data.get('format')!r}")
    return Snapshot.model_validate(data)


def dumps(snap: Snapshot) -> str:
    return json.dumps(snap.model_dump(mode="json"), ensure_ascii=False, indent=None, sort_keys=False) + "\n"


# Text ---------------------------------------------------------------------------------------------------


def cut(text: str, limit: int) -> str:
    """``text`` stripped, and if longer than ``limit``, cut at the last space before it, marked."""
    text = text.strip()
    if len(text) <= limit:
        return text
    head = text[:limit]
    space = head.rfind(" ")
    return (head[:space] if space > limit // 2 else head).rstrip() + CUT_MARK


class Scrubber:
    """Replaces known people in text with their pseudonyms, and removes addresses and trailers.

    ``logins`` maps lower-case logins to pseudonyms, ``names`` git author names (and their parts) to
    pseudonyms. Both become one pattern each, longest first, so a longer name wins over its parts."""

    def __init__(self, logins: Mapping[str, str], names: Mapping[str, str]) -> None:
        self.logins = dict(logins)
        self.names = {name: pseudonym for name, pseudonym in names.items() if len(name) >= 4}
        self._names = _alternation(self.names, r"(?<!\w)(", r")(?!\w)")
        # Logins as whole words anywhere: @mentions, github.com/<login>/..., home folders, owner/repo.
        self._logins = _alternation(self.logins, r"(?i)(?<![\w-])(", r")(?![\w-])")

    def __call__(self, text: str) -> str:
        text = _TRAILER.sub("", text)
        text = _EMAIL.sub("[email removed]", text)
        if self._names is not None:
            text = self._names.sub(lambda m: self.names[m.group(1)], text)
        if self._logins is not None:
            text = self._logins.sub(lambda m: self.logins[m.group(1).lower()], text)
        return text


def _alternation(words: Iterable[str], before: str, after: str) -> re.Pattern[str] | None:
    ordered = sorted(words, key=lambda w: (-len(w), w))
    if not ordered:
        return None
    return re.compile(before + "|".join(re.escape(w) for w in ordered) + after)


def name_parts(full: Mapping[str, str]) -> dict[str, str]:
    """Each full name, and each of its parts of five letters or more (a first name used alone, as in
    "thanks to <first name> for the review"), mapped to the pseudonym. A part shared by two people maps
    to neither."""
    out = dict(full)
    parts: dict[str, set[str]] = {}
    for name, pseudonym in full.items():
        for part in name.split():
            if len(part) >= 5 and part[0].isupper():
                parts.setdefault(part, set()).add(pseudonym)
    for part, who in parts.items():
        if len(who) == 1 and part not in out:
            out[part] = next(iter(who))
    return out


def numbers(pattern: re.Pattern[str], text: str) -> tuple[int, ...]:
    return tuple(sorted({int(m) for m in pattern.findall(text)}))


# Git ----------------------------------------------------------------------------------------------------


def _git(repo: Path, *args: str) -> str:
    done = subprocess.run(  # noqa: S603 - git with fixed arguments on the local clone
        ["git", "-c", "core.quotePath=false", *args],  # noqa: S607 - git from PATH
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
    )
    if done.returncode != 0:
        raise SnapshotError(f"git {args[0]} failed: {done.stderr.strip()}")
    return done.stdout


def _blobs(repo: Path, sha: str, paths: Iterable[str]) -> dict[str, str]:
    """The text of each path at ``sha``, through one ``git cat-file --batch``."""
    wanted = list(paths)
    request = "".join(f"{sha}:{p}\n" for p in wanted).encode()
    done = subprocess.run(
        ["git", "cat-file", "--batch"],  # noqa: S607 - git from PATH
        cwd=repo,
        input=request,
        capture_output=True,
        check=True,
    )
    out: dict[str, str] = {}
    data = done.stdout
    pos = 0
    for path in wanted:
        end = data.index(b"\n", pos)
        header = data[pos:end].split()
        if len(header) != 3:
            raise SnapshotError(f"{path} is missing at {sha}")
        size = int(header[2])
        out[path] = data[end + 1 : end + 1 + size].decode("utf-8", errors="replace")
        pos = end + 1 + size + 1
    return out


@dataclass(frozen=True)
class RawCommit:
    sha: str
    at: str
    name: str
    email: str
    message: str
    files: tuple[str, ...]


def read_commits(
    repo: Path, sha: str, *, limit: int | None = None, merges: bool = False, hide: Iterable[str] = ()
) -> list[RawCommit]:
    """Every commit reachable from ``sha``, oldest first, with the paths it touches (renames as a
    delete and an add, so every path is one that existed).

    ``limit`` keeps the newest ``limit`` commits only. ``merges`` gives a merge commit the paths it
    changed against its first parent (without it a merge touches no path). ``hide`` leaves out every
    commit reachable from those commits (a branch's own commits: its head, hiding the default branch)."""
    text = _git(
        repo,
        "log",
        "--reverse",
        "--no-renames",
        "--name-only",
        *(["--diff-merges=first-parent"] if merges else []),
        *([f"--max-count={limit}"] if limit is not None else []),
        "--format=%x1e%H%x1f%aI%x1f%an%x1f%ae%x1f%B%x1d",
        sha,
        *(f"^{h}" for h in hide),
    )
    out = []
    for record in text.split("\x1e")[1:]:
        head, _, names = record.partition("\x1d")
        commit_sha, at, name, email, message = head.split("\x1f", 4)
        files = tuple(sorted({n for n in names.split("\n") if n.strip()}))
        out.append(RawCommit(commit_sha, at, name, email.lower(), message.strip(), files))
    return out


def read_tags(repo: Path, sha: str) -> list[tuple[str, str, str]]:
    """``(tag, commit, commit time)`` for every tag whose commit is in the pinned history. A tag that
    names no commit (a tree or a blob) is left out."""
    rows = _git(repo, "for-each-ref", "refs/tags", "--format=%(refname:short)").split()
    reachable = set(_git(repo, "rev-list", sha).split())
    out = []
    for name in sorted(rows):
        try:
            commit = _git(repo, "rev-list", "-n", "1", name).strip()
        except SnapshotError:
            continue
        if commit in reachable:
            out.append((name, commit, _git(repo, "log", "-1", "--format=%cI", commit).strip()))
    return out


def tag_line(name: str, default: str = "relate") -> tuple[str, str]:
    """``("relate", "1.5.0")`` for ``v1.5.0``; ``("clients/go", "1.4.0")`` for ``clients/go/v1.4.0``. A tag
    with nothing before its version is on the ``default`` line."""
    m = _TAG_LINE.match(name)
    if not m:
        return name, ""
    return (m.group("line").rstrip("-/") or default), m.group("version")


def _version_key(version: str) -> tuple[int, ...]:
    return tuple(int(x) for x in re.findall(r"\d+", version))


def releases(
    repo: Path, sha: str, commit_set: set[str], *, line: str = "relate", within: set[str] | None = None
) -> list[Tag]:
    """Each tag with the commits it adds to its line: those reachable from it and not from the previous
    tag of the same line (all of its history for a line's first tag). ``line`` names the line of a bare
    version tag. With ``within``, only the tags whose commit is in it are kept (an older tag still marks
    where the next one's span starts)."""
    tags = read_tags(repo, sha)
    by_line: dict[str, list[tuple[str, str, str, str]]] = {}
    for name, commit, at in tags:
        tag_of, version = tag_line(name, line)
        by_line.setdefault(tag_of, []).append((name, commit, at, version))
    out = []
    for tag_of, group in sorted(by_line.items()):
        group.sort(key=lambda t: (_version_key(t[3]), t[2]))
        previous: str | None = None
        for name, commit, at, version in group:
            if within is not None and commit not in within:
                previous = commit
                continue
            span = f"{previous}..{commit}" if previous else commit
            added = [c for c in _git(repo, "rev-list", span).split() if c in commit_set]
            out.append(
                Tag(name=name, sha=commit, at=at, line=tag_of, version=version, includes=tuple(sorted(added)))
            )
            previous = commit
    return sorted(out, key=lambda t: t.name)


def module_of(path: str, packages: Iterable[str]) -> str:
    """The module a path belongs to: its deepest enclosing package folder, else its folder cut at two
    levels (``docs/adr``, ``.github/workflows``), else ``.`` for a file at the root."""
    best = ""
    for pkg in packages:
        if path.startswith(pkg + "/") and len(pkg) > len(best):
            best = pkg
    if best:
        return best
    parts = path.split("/")[:-1]
    return "/".join(parts[:2]) if parts else "."


# Front matter -------------------------------------------------------------------------------------------


def front_matter(text: str) -> tuple[dict[str, str], dict[str, list[str]], str]:
    """Scalars and lists from a markdown file's YAML front matter (the simple subset the ADR vault
    uses: ``key: value`` and ``key:`` followed by ``  - item`` lines), and the body after it."""
    m = _FRONTMATTER.match(text)
    if not m:
        return {}, {}, text
    scalars: dict[str, str] = {}
    lists: dict[str, list[str]] = {}
    current: str | None = None
    for line in m.group(1).splitlines():
        item = re.match(r"^\s+-\s+(.*)$", line)
        if item and current is not None:
            lists.setdefault(current, []).append(item.group(1).strip().strip("'\""))
            continue
        kv = re.match(r"^([A-Za-z_][\w-]*):\s*(.*)$", line)
        if kv:
            key, value = kv.group(1), kv.group(2).strip().strip("'\"")
            current = key
            if value:
                scalars[key] = value
    return scalars, lists, text[m.end() :]


def _resolve(base: str, target: str) -> str:
    return posixpath.normpath(posixpath.join(posixpath.dirname(base), target))


# Making the snapshot -----------------------------------------------------------------------------------


@dataclass
class _Identity:
    key: str
    kind: str
    first: str
    association: str | None = None


_ASSOCIATION_RANK = {"OWNER": 0, "MEMBER": 1, "COLLABORATOR": 2, "CONTRIBUTOR": 3}


def _is_bot(name: str, email: str = "") -> bool:
    return name.endswith(("[bot]", "-bot")) or email in {"actions@github.com"}


def make(raw: Path, *, repo: str = fetch.REPO, as_of: str | None = None) -> Snapshot:
    """The snapshot of the raw fetch in ``raw`` (``raw/repo`` the clone, ``raw/github`` the pages).

    With ``as_of`` (an ISO time, the pinned commit's date), the issues and pull requests are cut at that
    time first: see ``items_as_of``."""
    clone, pinned = open_raw(raw, repo)
    api = fetch.api_summary(raw)
    raw_items = sorted(fetch.load_pages(raw, "issues"), key=lambda i: int(i["number"]))
    if as_of is not None:
        raw_items = items_as_of(raw_items, as_of)
    raw_labels = fetch.load_pages(raw, "labels")
    commits = read_commits(clone, pinned)
    commit_set = {c.sha for c in commits}
    who = identify(raw_items, commits)
    files, packages, docs = documents(clone, pinned, who.scrub)
    pulls = {int(i["number"]) for i in raw_items if i["kind"] == "pull"}
    return Snapshot(
        format=FORMAT,
        source=Source(
            repo=repo,
            sha=pinned,
            committed_at=commit_time(clone, pinned),
            fetched_at=str(api["fetched_at"]),
            api_calls=int(api["calls"]),
            api_items=dict(api["items"]),
            user_agent=str(api["user_agent"]),
            item_chars=ITEM_CHARS,
            text_chars=TEXT_CHARS,
        ),
        people=who.people,
        labels=label_rows(raw_labels),
        files=files,
        packages=packages,
        commits=tuple(commit_rows(commits, who, pulls)),
        tags=tuple(releases(clone, pinned, commit_set)),
        docs=docs,
        items=tuple(item_rows(raw_items, who, docs)),
    )


# The pieces of a snapshot, which another world's snapshot (anyrepo/snapshot.py) reuses -------------------


def _when(text: str) -> datetime:
    at = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if at.tzinfo is None:
        raise SnapshotError(f"{text} has no time zone")
    return at


def items_as_of(raw_items: Iterable[Mapping[str, Any]], at: str) -> list[dict[str, Any]]:
    """The raw issues and pull requests as they stood at ``at`` (an ISO time with a zone), as far as the
    API's fields can tell.

    An item created after ``at`` is dropped. An item closed after ``at`` was still open then: its state
    becomes ``open`` and its ``closed_at``, ``merged_at`` and ``state_reason`` are cleared, so a pull
    request merged after ``at`` counts as open and unmerged. An item closed at or before ``at`` keeps its
    fields. Titles, bodies and labels stay as the API gives them today: edits and label changes made after
    ``at`` cannot be undone from these fields."""
    pin = _when(at)
    out = []
    for i in raw_items:
        if _when(str(i["created_at"])) > pin:
            continue
        row = dict(i)
        closed = row.get("closed_at") or row.get("merged_at")
        if closed and _when(str(closed)) > pin:
            row.update(state="open", state_reason=None, closed_at=None, merged_at=None)
        out.append(row)
    return out


def open_raw(raw: Path, repo: str) -> tuple[Path, str]:
    """The clone in ``raw`` and the pinned commit, checked to be ``repo``'s."""
    clone = raw / "repo"
    if not (clone / ".git").is_dir():
        raise SnapshotError(f"{clone} is not a clone; run edgewise world relate-fetch")
    pin = read_pin(raw)
    if pin["repo"] != repo:
        raise SnapshotError(f"{raw} holds a fetch of {pin['repo']}, not {repo}")
    return clone, str(pin["sha"])


def commit_time(clone: Path, sha: str) -> str:
    return _git(clone, "log", "-1", "--format=%cI", sha).strip()


@dataclass(frozen=True)
class Identities:
    """Who is who: each identity's pseudonym, the identity behind each commit, the scrubber that puts the
    pseudonyms in text, and the people (every identity that authored an item or a commit)."""

    handle: Mapping[str, str]
    commit_key: Mapping[str, str]
    scrub: Scrubber
    people: tuple[Person, ...]

    def author_of(self, sha: str) -> str:
        return self.handle[self.commit_key[sha]]

    def login(self, login: str) -> str:
        return self.handle[login.lower()]


def identify(
    raw_items: Iterable[Mapping[str, Any]],
    commits: Iterable[RawCommit],
    *,
    named: Iterable[tuple[str, str]] = (),
) -> Identities:
    """People: logins from GitHub, git authors matched to them, then pseudonyms by first activity.

    ``named`` are ``(login, time)`` pairs for logins the text names that authored nothing here (a merge
    commit's subject names the owner of the branch it merged). Each gets a pseudonym in the same order,
    so the text never shows the login, but no Person: nothing in the snapshot is theirs."""
    raw_items = list(raw_items)
    commits = list(commits)
    pulls = {int(i["number"]): i for i in raw_items if i["kind"] == "pull"}
    votes: dict[str, Counter[str]] = {}
    for c in commits:
        noreply = _NOREPLY.match(c.email)
        if noreply:
            votes.setdefault(c.email, Counter())[noreply.group(1).lower()] += 100
        m = _SQUASHED.search(c.message.splitlines()[0] if c.message else "")
        pr = pulls.get(int(m.group(1))) if m else None
        if pr and pr.get("login") and pr.get("merged_at"):
            votes.setdefault(c.email, Counter())[str(pr["login"]).lower()] += 1
    login_of_email = {email: v.most_common(1)[0][0] for email, v in votes.items()}

    identities: dict[str, _Identity] = {}

    def seen(key: str, kind: str, at: str, association: str | None = None) -> None:
        ident = identities.get(key)
        if ident is None:
            identities[key] = ident = _Identity(key, kind, at)
        ident.first = min(ident.first, at)
        if association in _ASSOCIATION_RANK and (
            ident.association is None or _ASSOCIATION_RANK[association] < _ASSOCIATION_RANK[ident.association]
        ):
            ident.association = association

    for i in raw_items:
        if i.get("login"):
            login = str(i["login"]).lower()
            bot = i.get("user_type") == "Bot" or _is_bot(login)
            seen(login, "bot" if bot else "human", str(i["created_at"]), i.get("association"))
    commit_key: dict[str, str] = {}
    names: dict[str, str] = {}
    for c in commits:
        key = login_of_email.get(c.email) or ("git:" + c.email)
        bot = _is_bot(c.name, c.email) or key.endswith("[bot]")
        if bot and key.startswith("git:"):
            key = c.name.lower()
        commit_key[c.sha] = key
        names.setdefault(c.name, key)
        kind = "bot" if bot else (identities[key].kind if key in identities else "human")
        seen(key, kind, c.at)
    authors = set(identities)
    for login, at in sorted(named):
        if login.lower() not in authors:
            seen(login.lower(), "bot" if _is_bot(login.lower()) else "human", at)

    handle: dict[str, str] = {}
    humans = sorted((i for i in identities.values() if i.kind == "human"), key=lambda i: (i.first, i.key))
    for n, ident in enumerate(humans, start=1):
        handle[ident.key] = f"contributor-{n:03d}"
    for ident in identities.values():
        if ident.kind == "bot":
            handle[ident.key] = ident.key
    scrub = Scrubber(
        logins={
            k: handle[k] for k, i in identities.items() if i.kind == "human" and not k.startswith("git:")
        },
        names=name_parts(
            {name: handle[key] for name, key in names.items() if identities[key].kind == "human"}
        ),
    )
    people = tuple(
        sorted(
            (
                Person(handle=handle[i.key], kind=i.kind, association=i.association)
                for i in identities.values()
                if i.key in authors
            ),
            key=lambda p: p.handle,
        )
    )
    return Identities(handle, commit_key, scrub, people)


def documents(
    clone: Path, pinned: str, scrub: Scrubber
) -> tuple[tuple[str, ...], tuple[str, ...], tuple[Doc, ...]]:
    """The files, the package folders and the markdown documents at the pinned commit."""
    files = tuple(sorted(_git(clone, "ls-tree", "-r", "--name-only", pinned).splitlines()))
    packages = tuple(
        sorted({posixpath.dirname(f) for f in files if posixpath.basename(f) in MANIFESTS and "/" in f})
    )
    md_paths = [f for f in files if f.endswith(".md")]
    texts = _blobs(clone, pinned, md_paths)
    md_set = set(md_paths)
    adr_path = {int(m.group(1)): p for p in md_paths if (m := _ADR_PATH.match(p))}
    docs = []
    for path in md_paths:
        scalars, lists, body = front_matter(texts[path])
        full = scrub(body)
        links = {_resolve(path, t) for t in _MD_LINK.findall(full) if "://" not in t}
        for wl in [
            *_WIKILINK.findall(full),
            *(w for v in lists.values() for w in _WIKILINK.findall(" ".join(v))),
        ]:
            links.add(_resolve("docs/x", wl.strip() + ".md"))
        supersedes = {
            _resolve("docs/x", w.strip() + ".md")
            for v in lists.get("SUPERSEDES", [])
            for w in _WIKILINK.findall(v)
        }
        heading = _HEADING.search(body)
        title = scalars.get("title") or (heading.group(1) if heading else posixpath.basename(path)[:-3])
        docs.append(
            Doc(
                path=path,
                title=scrub(title),
                body=cut(full, TEXT_CHARS),
                meta={
                    k: scrub(v) for k, v in sorted(scalars.items()) if k in {"status", "area", "date", "type"}
                },
                tags=tuple(lists.get("tags", [])),
                refs=tuple(sorted(link for link in links if link in md_set and link != path)),
                supersedes=tuple(sorted(s for s in supersedes if s in md_set and s != path)),
                adrs=tuple(n for n in numbers(_ADR_REF, full) if n in adr_path and adr_path[n] != path),
            )
        )
    return files, packages, tuple(docs)


def commit_rows(commits: Iterable[RawCommit], who: Identities, pulls: Collection[int]) -> list[Commit]:
    """Each commit, its author a pseudonym, its text scrubbed and cut, and the pull request its squash
    subject names when that pull request is among ``pulls``."""
    out = []
    for c in commits:
        subject, _, rest = c.message.partition("\n")
        m = _SQUASHED.search(subject)
        out.append(
            Commit(
                sha=c.sha,
                at=c.at,
                author=who.author_of(c.sha),
                subject=who.scrub(subject.strip()),
                body=cut(who.scrub(rest), TEXT_CHARS),
                files=c.files,
                pull=int(m.group(1)) if m and int(m.group(1)) in pulls else None,
            )
        )
    return out


def item_rows(raw_items: Iterable[Mapping[str, Any]], who: Identities, docs: Iterable[Doc]) -> list[Item]:
    """Each issue and pull request, scrubbed and cut, with the references its full text makes to the
    other items, the ADRs and the documents."""
    raw_items = list(raw_items)
    md_set = {d.path for d in docs}
    adr_path = {n: p for p in sorted(md_set) if (n := adr_number(p)) is not None}
    known = {int(i["number"]) for i in raw_items}
    items = []
    for i in raw_items:
        number = int(i["number"])
        text = f"{i['title']}\n{i['body']}"
        full = who.scrub(str(i["body"]))
        doc_links = set(_REPO_MD.findall(text))
        items.append(
            Item(
                number=number,
                kind=str(i["kind"]),
                title=who.scrub(str(i["title"])),
                body=cut(full, ITEM_CHARS),
                state="merged" if i.get("merged_at") else str(i["state"]),
                state_reason=i.get("state_reason"),
                draft=bool(i.get("draft")),
                created_at=str(i["created_at"]),
                closed_at=i.get("closed_at"),
                merged_at=i.get("merged_at"),
                author=who.login(str(i["login"])) if i.get("login") else None,
                labels=tuple(i.get("labels") or ()),
                fixes=tuple(n for n in numbers(_CLOSES, text) if n in known and n != number),
                mentions=tuple(n for n in numbers(_HASH_REF, text) if n in known and n != number),
                adrs=tuple(n for n in numbers(_ADR_REF, text) if n in adr_path),
                docs=tuple(sorted(d for d in doc_links if d in md_set)),
            )
        )
    return items


def label_rows(raw_labels: Iterable[Mapping[str, Any]]) -> tuple[Label, ...]:
    return tuple(sorted((Label(**lab) for lab in raw_labels), key=lambda lab: lab.name))


def adr_number(path: str) -> int | None:
    """The ADR number of a path in the ADR vault (``docs/adr/0711-...md``), else None."""
    m = _ADR_PATH.match(path)
    return int(m.group(1)) if m else None


def write_pin(raw: Path, repo: str, sha: str) -> None:
    raw.mkdir(parents=True, exist_ok=True)
    body = {"repo": repo, "sha": sha, "pinned_at": fetch.now()}
    (raw / "pin.json").write_text(json.dumps(body, indent=1) + "\n", encoding="utf-8")


def read_pin(raw: Path) -> dict[str, Any]:
    path = raw / "pin.json"
    if not path.is_file():
        raise SnapshotError(f"{raw} has no pinned commit; run edgewise world relate-fetch")
    pin: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return pin
