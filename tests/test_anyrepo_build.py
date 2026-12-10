"""Any repository as a world: the fetch, the snapshot, the build, the role grants and the command.

Offline: every socket connection fails in this module, the API pages come from a getter (or a stand-in
for ``urlopen``), and the clone is of a git repository the tests make. Every name, login, address and
text here is made up.
"""

from __future__ import annotations

import dataclasses
import json
import os
import pickle
import re
import socket
import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from edgewise import HashEmbedder, Home, Schema, Store, region
from edgewise.anyrepo import build as b
from edgewise.anyrepo import fetch as f
from edgewise.anyrepo import grants as g
from edgewise.anyrepo import snapshot as s
from edgewise.anyrepo.world import ROLES, WorldDir, WorldError, check_repo
from edgewise.cli import app
from edgewise.grants import Grant
from edgewise.relate_world import fetch as base
from edgewise.relate_world.build import BuildError
from edgewise.relate_world.snapshot import Label
from edgewise.scope import MAX_START, Scope

# The schema file the package reads (build.SCHEMA_FILE), by path, so a test that patches SCHEMA_FILE does
# not change what the others read.
SCHEMA = Path(b.__file__).with_name("github-repo.schema.toml")
DIMS = 64
REPO = "acme/widget"
API = f"{base.API}/repos/{REPO}"
TOKEN = "test-token-not-real-6e1f0c"
PRIVATE = ("Adele", "Robin", "Casey", "Sample", "Example", "Stranger", "adelex", "gsample", "rsample")


@pytest.fixture(autouse=True, scope="module")
def no_network() -> Iterator[None]:
    """Every socket connection fails here, from the first fixture on."""

    def refuse(*_args: Any, **_kw: Any) -> None:
        raise AssertionError("a test tried to open a network connection")

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(socket.socket, "connect", refuse)
        mp.setattr(socket.socket, "connect_ex", refuse)
        mp.setattr(socket, "create_connection", refuse)
        yield


def github_schema_text() -> str:
    """The world's schema with the hashing embedder, so tests run offline and fast."""
    text = SCHEMA.read_text()
    text = re.sub(r'embedding_model = ".*"', f'embedding_model = "edgewise/hash-v1-{DIMS}"', text)
    return re.sub(r"embedding_dimensions = \d+", f"embedding_dimensions = {DIMS}", text)


def github_schema() -> Schema:
    return Schema.from_toml(github_schema_text())


# The repository ------------------------------------------------------------------------------------------


def _git(repo: Path, *args: str, env: dict[str, str] | None = None) -> str:
    done = subprocess.run(
        ["git", "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false", *args],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
        env={**os.environ, **(env or {})},
    )
    return done.stdout.strip()


def _who(name: str, email: str, when: str) -> dict[str, str]:
    return {
        "GIT_AUTHOR_NAME": name,
        "GIT_AUTHOR_EMAIL": email,
        "GIT_COMMITTER_NAME": name,
        "GIT_COMMITTER_EMAIL": email,
        "GIT_AUTHOR_DATE": when,
        "GIT_COMMITTER_DATE": when,
    }


ADELE = ("Adele Example", "adele@example.org")
ROBIN = ("Robin Sample", "12345+gsample@users.noreply.github.com")
CASEY = ("Casey Stranger", "casey@example.net")


def _commit(repo: Path, who: tuple[str, str], day: int, message: str) -> str:
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", message, env=_who(*who, f"2026-03-{day:02d}T10:00:00+00:00"))
    return _git(repo, "rev-parse", "HEAD")


def _write(repo: Path, path: str, text: str) -> None:
    (repo / path).parent.mkdir(parents=True, exist_ok=True)
    (repo / path).write_text(text)


def make_source(root: Path) -> dict[str, str]:
    """The repository the world is cloned from: main, a merged branch, two unmerged branches, a tag."""
    root.mkdir(parents=True)
    _git(root, "init", "-q", "-b", "main")
    _write(root, "README.md", "# Widget\n\nA small parser. Read docs/guide.md first.\n")
    _write(root, "core/Cargo.toml", "[package]\nname = 'core'\n")
    _write(root, "core/src/lib.rs", "pub fn parse() {}\n")
    _write(
        root,
        "docs/adr/0001-first-decision.md",
        "---\nstatus: accepted\n---\n# First decision\n\nParse lazily.\n",
    )
    c1 = _commit(root, ADELE, 1, "Start the widget (#1)\n")
    _write(root, "docs/guide.md", "# Guide\n\nSee [the decision](adr/0001-first-decision.md).\n")
    c2 = _commit(root, ROBIN, 2, "Document the parser (#2)\n")
    _write(root, "core/src/lib.rs", "pub fn parse() { /* fixed */ }\n")
    c3 = _commit(root, ROBIN, 3, "Fix the parser (#4)\n\nFixes #3.\n")
    _git(root, "tag", "v0.1.0")
    _git(root, "checkout", "-q", "-b", "tidy")
    _write(root, "core/src/lib.rs", "pub fn parse() { /* tidy */ }\n")
    t1 = _commit(root, ROBIN, 4, "Tidy the parser\n")
    _git(root, "checkout", "-q", "main")
    msg = "Merge pull request #6 from rsample-dev/tidy\n\nTidy up.\n"
    _git(root, "merge", "-q", "--no-ff", "tidy", "-m", msg, env=_who(*ADELE, "2026-03-05T10:00:00+00:00"))
    merge = _git(root, "rev-parse", "HEAD")
    _git(root, "checkout", "-q", "-b", "adelex/secret-plan", c3)
    _write(root, "core/src/plan.rs", "// the next parser\n")
    _write(root, "docs/guide.md", "# Guide\n\nThe next parser, before anyone knows.\n")
    b1 = _commit(root, ADELE, 7, "Plan the next parser\n")
    _git(root, "checkout", "-q", "-b", "experiment", c1)
    _write(root, "core/src/lib.rs", "pub fn parse() { todo!() }\n")
    e1 = _commit(root, CASEY, 8, "Try something\n")
    _git(root, "checkout", "-q", "main")
    return {"c1": c1, "c2": c2, "c3": c3, "t1": t1, "merge": merge, "b1": b1, "e1": e1}


# The API ------------------------------------------------------------------------------------------------


def _item(number: int, login: str, title: str, body: str = "", **kw: Any) -> dict[str, Any]:
    raw: dict[str, Any] = {
        "number": number,
        "title": title,
        "body": body,
        "state": kw.pop("state", "closed"),
        "created_at": f"2026-03-{number:02d}T09:00:00Z",
        "closed_at": None,
        "user": {"login": login, "type": "User"},
        "author_association": "CONTRIBUTOR",
        "labels": [{"name": n} for n in kw.pop("labels", [])],
        "draft": kw.pop("draft", False),
    }
    if kw.pop("pull", False):
        raw["pull_request"] = {"merged_at": kw.pop("merged_at", None)}
    return raw


MERGED = "2026-03-10T00:00:00Z"
ITEMS = [
    _item(1, "adelex", "Start the widget", "First cut.", pull=True, merged_at=MERGED),
    _item(2, "gsample", "Document the parser", "Adds the guide.", pull=True, merged_at=MERGED),
    _item(3, "gsample", "Parser drops a token", "Seen by Adele too.", labels=["bug"]),
    _item(4, "gsample", "Fix the parser", "Fixes #3.", pull=True, merged_at=MERGED),
    _item(5, "adelex", "The guide is unclear", "Which parser?", labels=["documentation"], state="open"),
    _item(6, "gsample", "Tidy up", "", pull=True, merged_at=MERGED),
    _item(7, "gsample", "Overflow in the parser", "Crash at offset 12.", labels=["security"], state="open"),
    _item(
        8, "adelex", "WIP: a new parser", "Rewrites docs/guide.md too.", pull=True, draft=True, state="open"
    ),
    _item(9, "gsample", "Typo in docs/guide.md", "Second line.", state="open"),
    _item(10, "adelex", "Add a command line", "", state="open"),
    _item(11, "gsample", "Fix the typo", "Fixes #9.", pull=True, state="open"),
]
LABELS = [
    {"name": "bug", "description": "Broken"},
    {"name": "documentation", "description": "Docs and guides"},
    {"name": "security", "description": "Reports we keep private"},
    {"name": "wontfix", "description": ""},
]
RELEASES = [
    {"tag_name": "v9.9.9", "name": "Gone", "body": "A tag nobody kept.", "prerelease": True, "draft": False},
    {"tag_name": "v0.2.0", "name": "Next, embargoed", "body": "Fixes the overflow.", "draft": True},
    {
        "tag_name": "v0.1.0",
        "name": "First release by @adelex",
        "body": "Thanks @gsample and Adele Example.",
        "prerelease": False,
        "draft": False,
    },
]
ABOUT = {
    "full_name": REPO,
    "description": "A small parser, kept by adelex.",
    "default_branch": "main",
    "private": False,
    "visibility": "public",
    "owner": {"login": "acme"},
}
ISSUES_URL = f"{API}/issues?state=all&sort=created&direction=desc&per_page={base.PER_PAGE}"


def _page(body: Any, link: str = "", remaining: int = 40) -> base.Response:
    headers = {"x-ratelimit-remaining": str(remaining), "x-ratelimit-reset": "1800000000"}
    if link:
        headers["link"] = f'<{link}>; rel="next"'
    return base.Response(200, headers, json.dumps(body).encode())


def pages() -> dict[str, base.Response]:
    newest = sorted(ITEMS, key=lambda i: -int(i["number"]))
    return {
        API: _page(ABOUT),
        f"{API}/labels?per_page={base.PER_PAGE}": _page(LABELS),
        ISSUES_URL: _page(newest),
        f"{API}/releases?per_page={base.PER_PAGE}": _page(RELEASES),
    }


class Server:
    """A getter that serves the fixture's pages and counts the calls."""

    def __init__(self, served: dict[str, base.Response] | None = None) -> None:
        self.pages = served if served is not None else pages()
        self.calls: list[str] = []

    def __call__(self, url: str) -> base.Response:
        self.calls.append(url)
        return self.pages[url]


@pytest.fixture(scope="module")
def source(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, dict[str, str]]:
    root = tmp_path_factory.mktemp("source") / "widget"
    return root, make_source(root)


def fetch_world(raw: Path, src: Path, **kw: Any) -> Server:
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(f, "CLONE_URL", str(src))
        f.clone_and_pin(REPO, raw)
    server = Server()
    f.fetcher(REPO, raw, get=server, **kw).run()
    return server


@pytest.fixture(scope="module")
def raw(source: tuple[Path, dict[str, str]], tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("world") / "raw"
    fetch_world(out, source[0])
    return out


@pytest.fixture(scope="module")
def snap(raw: Path) -> s.GitHubSnapshot:
    return s.make(raw, REPO)


@pytest.fixture(scope="module")
def built(snap: s.GitHubSnapshot, tmp_path_factory: pytest.TempPathFactory) -> b.Built:
    wd = WorldDir(tmp_path_factory.mktemp("built") / "acme" / "widget")
    return b.build(snap, wd, schema=github_schema(), embedder=HashEmbedder(DIMS))


def node(label: str, key: str) -> str:
    return f"{label}:{key}"


def edges(world: Any, rel: str) -> set[tuple[str, str]]:
    return set(world.workspace.edges.get(rel, []))


# The labels a rule fences ------------------------------------------------------------------------------


def test_security_labels_are_words_of_their_own() -> None:
    for name, about in [
        ("security", ""),
        ("Security fix", ""),
        ("type: vulnerability", ""),
        ("vulnerabilities", ""),
        ("vulnerable-dependency", ""),
        ("vuln", ""),
        ("CVE", ""),
        ("cve-2026-0001", ""),
        ("advisory", ""),
        ("GHSA", ""),
        ("security_review", ""),
        ("securityfix", ""),
        ("ghsa-xxxx-yyyy", ""),
        ("p1", "A security report"),
        ("bug", "Not a security issue"),  # fenced: fencing too much costs only public items
    ]:
        assert g.is_security(name, about), name
    for name, about in [
        ("bug", "Broken"),
        ("insecure-defaults", ""),
        ("secured", ""),
        ("advisors", ""),
        ("discover", ""),
        ("documentation", "Docs"),
        ("cvent", ""),
    ]:
        assert not g.is_security(name, about), name
    assert g.is_docs("documentation")
    assert g.is_docs("type: docs")
    assert g.is_docs("area/doc")
    assert not g.is_docs("docker")
    assert not g.is_docs("dock")
    assert not g.is_docs("docs", "security advisories")  # a security label is never a way in


# The fetch ----------------------------------------------------------------------------------------------


def test_fetch_reads_the_repository_labels_issues_and_releases(raw: Path) -> None:
    st = f.state(raw)
    assert [c["url"] for c in st["calls"]] == [
        API,
        f"{API}/labels?per_page={base.PER_PAGE}",
        ISSUES_URL,
        f"{API}/releases?per_page={base.PER_PAGE}",
    ]
    assert all("authenticated" not in c for c in st["calls"])
    summary = f.summary(raw)
    assert summary["items"] == {"issues": 11, "labels": 4, "releases": 3, "repo": 1}
    assert summary["authenticated"] is False
    assert summary["cut"] == {"issues": False, "labels": False, "releases": False, "repo": False}
    assert f.check_public(raw)["default_branch"] == "main"
    saved = base.load_pages(raw, "releases")
    draft = next(r for r in saved if r["tag"] == "v0.2.0")
    assert draft == {"tag": "v0.2.0", "draft": True}  # nothing of a draft's text is kept
    assert "embargoed" not in (raw / "github" / "releases-001.json").read_text()
    pin = json.loads((raw / "pin.json").read_text())
    assert pin["default_branch"] == "main"
    assert sorted(pin["branches"]) == ["adelex/secret-plan", "experiment", "tidy"]


def test_a_rerun_with_everything_in_place_makes_no_request(
    raw: Path, source: tuple[Path, dict[str, str]]
) -> None:
    pinned = json.loads((raw / "pin.json").read_text())["sha"]
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(f, "CLONE_URL", "/nowhere")  # a clone would fail
        assert f.clone_and_pin(REPO, raw) == (pinned, False)
    server = Server()
    assert f.fetcher(REPO, raw, get=server).run() == {"repo": 1, "labels": 4, "issues": 11, "releases": 3}
    assert server.calls == []
    assert pinned == source[1]["merge"]


def test_fetch_stops_at_the_item_cap_and_carries_on_under_a_higher_one(tmp_path: Path) -> None:
    page2 = f"{API}/issues?page=2"
    served = pages()
    served[ISSUES_URL] = _page([_item(n, "a", "t") for n in range(250, 150, -1)], link=page2)
    served[page2] = _page([_item(n, "a", "t") for n in range(150, 50, -1)], link=f"{API}/issues?page=3")
    served[f"{API}/issues?page=3"] = _page([_item(n, "a", "t") for n in range(50, 0, -1)])
    server = Server(served)
    assert f.fetcher(REPO, tmp_path, get=server, max_items=100).run()["issues"] == 100
    assert f.summary(tmp_path)["cut"]["issues"] is True
    assert server.calls.count(page2) == 0
    # A higher cap reads the next page only; then the cap holds again.
    assert f.fetcher(REPO, tmp_path, get=server, max_items=200).run()["issues"] == 200
    assert server.calls[-1] == page2
    assert f.summary(tmp_path)["cut"]["issues"] is True
    assert f.fetcher(REPO, tmp_path, get=server, max_items=1000).run()["issues"] == 250
    assert f.summary(tmp_path)["cut"]["issues"] is False
    assert len(server.calls) == 6
    assert f.fetcher(REPO, tmp_path, get=server, max_items=1000).run()["issues"] == 250
    assert len(server.calls) == 6


def test_fetch_keeps_the_reserve_until_the_reading_resets(tmp_path: Path) -> None:
    served = pages()
    served[API] = base.Response(200, {"x-ratelimit-remaining": "5", "x-ratelimit-reset": "1800000000"}, b"{}")
    server = Server(served)
    with pytest.raises(base.FetchError, match=r"5 unauthenticated calls left, the reserve is 5; rerun after"):
        f.fetcher(REPO, tmp_path, get=server).run()
    assert server.calls == [API]
    # The same reading after its reset time no longer holds.
    state = json.loads((tmp_path / "github" / "state.json").read_text())
    state["calls"][-1]["reset_at"] = "2020-01-01T00:00:00Z"
    (tmp_path / "github" / "state.json").write_text(json.dumps(state))
    f.fetcher(REPO, tmp_path, get=Server()).run()
    # Spent: the API says so, and the message says when a rerun resumes.
    spent = Server(
        {API: base.Response(403, {"x-ratelimit-remaining": "0", "x-ratelimit-reset": "1800000000"}, b"")}
    )
    with pytest.raises(
        base.FetchError, match=r"rate limit is spent .* rerun after 2027-01-15T08:00:00Z to resume"
    ):
        f.fetcher(REPO, tmp_path / "other", get=spent).run()


def test_fetch_refuses_a_repository_that_is_not_public(tmp_path: Path) -> None:
    served = pages()
    served[API] = _page({**ABOUT, "private": True, "visibility": "private"})
    f.fetcher(REPO, tmp_path, get=Server(served), only=("repo",)).run()
    with pytest.raises(base.FetchError, match="not public"):
        f.check_public(tmp_path)


class _Answer:
    def __init__(self, resp: base.Response) -> None:
        self.status = resp.status
        self.headers = resp.headers
        self.body = resp.body

    def read(self) -> bytes:
        return self.body

    def __enter__(self) -> _Answer:
        return self

    def __exit__(self, *_exc: object) -> None:
        return None


class FakeUrlopen:
    """``urllib.request.urlopen`` for the API: serves the fixture's pages and keeps each request."""

    def __init__(self, served: dict[str, base.Response] | None = None, fail: Exception | None = None) -> None:
        self.pages = served if served is not None else pages()
        self.fail = fail
        self.requests: list[Any] = []

    def __call__(self, request: Any, timeout: float = 0, context: Any = None) -> _Answer:
        self.requests.append(request)
        if self.fail is not None:
            raise self.fail
        resp = self.pages[request.full_url]
        if request.get_header("Authorization"):  # a token has its own 5,000 calls an hour
            resp = dataclasses.replace(resp, headers={**resp.headers, "x-ratelimit-remaining": "4999"})
        return _Answer(resp)


def test_a_token_goes_in_the_header_and_nowhere_else(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    opener = FakeUrlopen()
    monkeypatch.setattr("urllib.request.urlopen", opener)
    credential = f.credential_from_env({"GH_TOKEN": f" {TOKEN} "})
    assert credential is not None
    assert TOKEN not in f"{credential} {credential!r} {[credential]}"
    with pytest.raises(TypeError):
        pickle.dumps(credential)
    f.fetcher(REPO, tmp_path, credential=credential).run()
    assert [r.get_header("Authorization") for r in opener.requests] == [f"Bearer {TOKEN}"] * 4
    # Held apart from the headers urllib copies to a redirect, so it never follows one to another host.
    assert all("Authorization" not in r.headers for r in opener.requests)
    assert all(r.full_url.startswith(f"{base.API}/") and TOKEN not in r.full_url for r in opener.requests)
    assert {r.get_header("User-agent") for r in opener.requests} == {base.USER_AGENT}
    assert f.summary(tmp_path)["authenticated"] is True
    # Without a token, no header.
    plain = FakeUrlopen()
    monkeypatch.setattr("urllib.request.urlopen", plain)
    f.fetcher(REPO, tmp_path / "plain").run()
    assert all(r.get_header("Authorization") is None for r in plain.requests)
    # A failed connection names no token, and carries no cause that holds the request.
    monkeypatch.setattr("urllib.request.urlopen", FakeUrlopen(fail=OSError(f"refused: Bearer {TOKEN}")))
    with pytest.raises(base.FetchError) as caught:
        f.fetcher(REPO, tmp_path / "failed", credential=credential).run()
    assert TOKEN not in str(caught.value)
    assert caught.value.__cause__ is None
    assert caught.value.__suppress_context__
    out = capsys.readouterr()
    assert TOKEN not in out.out + out.err
    for path in tmp_path.rglob("*"):
        if path.is_file():
            assert TOKEN.encode() not in path.read_bytes(), path


def test_the_default_limits_fit_an_hour() -> None:
    assert f.limits(False) == (f.MAX_CALLS, f.RESERVE)
    assert f.MAX_CALLS + f.RESERVE <= 60
    # A full unauthenticated world: the repository, a page of labels, the issues, the releases.
    assert 1 + 1 + f.MAX_ITEMS // base.PER_PAGE + f.RELEASE_PAGES <= f.MAX_CALLS
    assert f.limits(True) == (f.MAX_CALLS_TOKEN, f.RESERVE_TOKEN)
    assert f.credential_from_env({}) is None
    assert f.credential_from_env({"GITHUB_TOKEN": "  "}) is None


# The snapshot -------------------------------------------------------------------------------------------


def test_snapshot_is_pseudonymous(snap: s.GitHubSnapshot) -> None:
    text = s.dumps(snap)
    for private in (*PRIVATE, "example.org", "example.net", "noreply"):
        assert private not in text, private
    assert snap.format == s.FORMAT
    assert snap.source.description.startswith("A small parser, kept by contributor-")
    assert {p.kind for p in snap.people} == {"human"}
    assert len(snap.people) == 3  # Adele, Robin, Casey; the login a merge subject names is no person
    merge = next(c for c in snap.commits if c.subject.startswith("Merge pull request #6"))
    assert re.fullmatch(r"Merge pull request #6 from contributor-\d{3}/tidy", merge.subject)
    assert merge.pull == 6
    assert merge.files == ("core/src/lib.rs",)  # against its first parent


def test_snapshot_reads_unmerged_branches(
    snap: s.GitHubSnapshot, source: tuple[Path, dict[str, str]]
) -> None:
    shas = source[1]
    names = [br.name for br in snap.branches]
    assert len(names) == 2  # tidy is merged
    assert "experiment" in names
    secret = next(br for br in snap.branches if br.name != "experiment")
    assert re.fullmatch(r"contributor-\d{3}/secret-plan", secret.name)
    assert secret.head == shas["b1"]
    assert secret.commits == (shas["b1"],)
    assert next(br for br in snap.branches if br.name == "experiment").commits == (shas["e1"],)
    held = {c.sha: c for c in snap.branch_commits}
    assert set(held) == {shas["b1"], shas["e1"]}
    assert held[shas["b1"]].files == ("core/src/plan.rs", "docs/guide.md")
    assert not set(held) & {c.sha for c in snap.commits}
    assert snap.source.caps["branches"] == s.Cap(limit=20, found=2, kept=2, cut=False)


def test_snapshot_attaches_release_notes_to_their_tags(snap: s.GitHubSnapshot) -> None:
    [tag] = snap.tags
    assert tag.name == "v0.1.0"
    assert tag.line == "widget"  # a bare version's line is the repository's name
    assert re.fullmatch(r"First release by @contributor-\d{3}", tag.title or "")
    assert tag.body is not None
    assert "Thanks @contributor-" in tag.body
    assert tag.prerelease is False
    caps = snap.source.caps
    # Two public releases, one on a tag the clone has; the draft's text never arrived.
    assert caps["release_notes"] == s.Cap(limit=None, found=2, kept=1, cut=True)
    assert "embargoed" not in s.dumps(snap)


def test_snapshot_is_deterministic_and_records_each_cap(
    raw: Path, snap: s.GitHubSnapshot, tmp_path: Path
) -> None:
    text = s.dumps(snap)
    assert s.dumps(s.make(raw, REPO)) == text
    path = tmp_path / "snapshot.json"
    path.write_text(text)
    assert s.load(path) == snap
    caps = snap.source.caps
    assert caps["commits"] == s.Cap(limit=s.MAX_COMMITS, found=5, kept=5, cut=False)
    assert caps["items"].cut is False
    small = s.make(raw, REPO, max_items=4, max_commits=2, max_branches=1)
    assert [i.number for i in small.items] == [8, 9, 10, 11]  # the newest
    assert small.source.caps["items"].cut is True
    assert len(small.commits) == 2
    assert small.source.caps["commits"] == s.Cap(limit=2, found=5, kept=2, cut=True)
    assert [br.name for br in small.branches] == ["experiment"]  # the most recently committed
    assert small.source.caps["branches"].cut is True
    assert small.tags == ()  # its commit is not among the two kept
    assert small.source.caps["tags"].cut is True


# The build ----------------------------------------------------------------------------------------------


def test_every_relationship_comes_from_the_data(built: b.Built, source: tuple[Path, dict[str, str]]) -> None:
    w = built.world
    sh = source[1]
    secret = next(br.name for br in w.snapshot.branches if br.name != "experiment")  # type: ignore[attr-defined]
    commit = {k: node("Commit", v) for k, v in sh.items()}
    assert edges(w, "MERGED_AS") == {
        ("PullRequest:1", commit["c1"]),
        ("PullRequest:2", commit["c2"]),
        ("PullRequest:4", commit["c3"]),
        ("PullRequest:6", commit["merge"]),
    }
    assert edges(w, "FIXES") == {("PullRequest:4", "Issue:3"), ("PullRequest:11", "Issue:9")}
    assert edges(w, "ON_BRANCH") == {
        (commit["b1"], f"Branch:{secret}"),
        (commit["e1"], "Branch:experiment"),
    }
    assert ("Branch:experiment", f"Repo:{REPO}") in edges(w, "IN_REPO")
    assert ("Label:wontfix", f"Repo:{REPO}") in edges(w, "IN_REPO")  # a label nothing carries
    assert ("Release:v0.1.0", f"Repo:{REPO}") in edges(w, "IN_REPO")
    assert edges(w, "INCLUDES") == {("Release:v0.1.0", commit[k]) for k in ("c1", "c2", "c3")}
    assert (commit["b1"], "Doc:docs/guide.md") in edges(w, "TOUCHES")
    assert "File:core/src/plan.rs" not in w.node_ids  # a path only a branch has
    assert ("PullRequest:8", "Doc:docs/guide.md") in edges(w, "REFERENCES")
    assert ("Issue:9", "Doc:docs/guide.md") in edges(w, "REFERENCES")
    assert ("Doc:docs/guide.md", "ADR:ADR-0001") in edges(w, "REFERENCES")
    assert ("Issue:7", "Label:security") in edges(w, "LABELED")
    labels = {w.schema.label_of(n) for n in w.node_ids}
    assert labels == set(w.schema.labels)
    assert not any(n.startswith(("Advisory:", "Repo:planted")) for n in w.node_ids)  # nothing planted
    repo = w.workspace.nodes["Repo"][0]
    assert repo["description"] == w.snapshot.source.description  # type: ignore[attr-defined]
    release = w.workspace.nodes["Release"][0]
    assert release["line"] == "widget"
    assert release["prerelease"] is False
    assert release["title"]


def _members(built: b.Built, role: str) -> set[str]:
    rule = built.rules.by_role[role]
    with Store.open(built.path) as store:
        return set(region.members(store, rule.scope.region_id))


def test_the_maintainer_holds_every_node(built: b.Built) -> None:
    assert _members(built, "maintainer") == built.world.node_ids
    assert built.rules.maintainer.starts == (f"Repo:{REPO}",)


def test_the_contributor_holds_everything_outside_the_fence(
    built: b.Built, source: tuple[Path, dict[str, str]]
) -> None:
    sh = source[1]
    w = built.world
    secret = next(n for n in w.node_ids if n.startswith("Branch:") and n != "Branch:experiment")
    casey = dict(edges(w, "AUTHORED_BY"))[node("Commit", sh["e1"])]
    fenced = {
        "Label:security",
        "Issue:7",
        "PullRequest:8",
        secret,
        "Branch:experiment",
        node("Commit", sh["b1"]),
        node("Commit", sh["e1"]),
        casey,  # only the fenced branch holds Casey's work
    }
    assert _members(built, "contributor") == w.node_ids - fenced
    scope = built.rules.contributor.scope
    assert scope.region is not None
    assert scope.region.exclude is not None
    assert sorted(scope.region.exclude.start) == sorted(
        ["Label:security", "PullRequest:8", secret, "Branch:experiment"]
    )
    assert scope.region.exclude.depth == 1
    assert scope.region.exclude.relationships == {"LABELED": "in", "ON_BRANCH": "in"}


def test_the_docs_role_holds_documents_and_what_is_tied_to_them(
    built: b.Built, source: tuple[Path, dict[str, str]]
) -> None:
    sh = source[1]
    assert _members(built, "docs") == {
        "Module:.",
        "Module:docs",
        "Module:docs/adr",
        "Doc:README.md",
        "Doc:docs/guide.md",
        "ADR:ADR-0001",
        node("Commit", sh["c1"]),  # touched README.md and the ADR
        node("Commit", sh["c2"]),  # touched the guide
        "PullRequest:1",  # merged as c1
        "PullRequest:2",  # merged as c2
        "Issue:9",  # names docs/guide.md
        "Issue:5",  # carries the docs label
        "Label:documentation",
    }
    assert built.rules.docs_labels == ("Label:documentation",)
    scope = built.rules.docs.scope
    assert scope.region is not None
    assert scope.region.depth == g.DOCS_DEPTH
    assert scope.region.exclude == built.rules.contributor.scope.region.exclude  # type: ignore[union-attr]


def test_the_scope_files_say_what_each_rule_does(built: b.Built) -> None:
    for role in ROLES:
        text = (built.path.parent / "scopes" / f"{role}.toml").read_text()
        assert text == built.rules.by_role[role].text
        assert Scope.from_toml(text).id == role
        assert "generated by edgewise world github from the\n# repository's own data" in text
        for private in PRIVATE:
            assert private not in text
    contributor = built.rules.contributor.text
    assert '"Label:security",  # a security label' in contributor
    assert '"PullRequest:8",  # an open draft pull request' in contributor
    assert '"Branch:experiment",  # an unmerged branch' in contributor
    assert '"Module:docs",  # holds 1 document' in built.rules.docs.text


def test_the_manifest_records_the_source_caps_and_regions(built: b.Built) -> None:
    body = b.manifest(built, snapshot="sha256:x", seconds={"total": 1.0})
    src = body["source"]
    assert src["repo"] == REPO
    assert src["authenticated"] is False
    assert src["api_calls"] == 4
    assert src["caps"]["branches"] == {"limit": 20, "found": 2, "kept": 2, "cut": False}
    assert src["caps"]["branches_in_store"]["cut"] is False
    assert (
        body["store"]["id"] == built.store_id == f"github-acme-widget-{built.world.snapshot.source.sha[:12]}"
    )
    assert body["store"]["bytes"] == built.path.stat().st_size
    assert body["fence"]["security_labels"] == ["security"]
    assert body["counts"]["nodes"]["Branch"] == 2
    roles = body["roles"]
    assert roles["maintainer"]["members"] == len(built.world.node_ids)
    assert roles["maintainer"]["kept_out"] == {}
    assert roles["contributor"]["kept_out"] == {
        "Branch": 2,
        "Commit": 2,
        "Issue": 1,
        "Label": 1,
        "Person": 1,
        "PullRequest": 1,
    }
    assert roles["docs"]["kept_out"] == {"Commit": 1, "PullRequest": 1}  # b1 via the guide, and draft #8
    assert json.dumps(body)  # plain JSON


def test_store_ids_fit_and_never_collide() -> None:
    sha = "a" * 40
    assert b.store_id("acme/widget", sha) == "github-acme-widget-aaaaaaaaaaaa"
    dotted, dashed = b.store_id("acme/wid.get", sha), b.store_id("acme/wid-get", sha)
    assert dotted != dashed
    long = b.store_id("o" * 39 + "/" + "n" * 100, sha)
    assert len(long) <= 64
    assert re.fullmatch(r"[A-Za-z0-9-]{1,64}", long)
    assert len(g.agent_name("o" * 39 + "/" + "n" * 100, "contributor")) <= 41
    assert g.agent_name("Acme/Wid.get", "docs") == "acme-wid-get-docs"


# The fence's budget and the checks ---------------------------------------------------------------------


def _labels(n: int) -> tuple[Label, ...]:
    return tuple(Label(name=f"security-{i:02d}") for i in range(n))


def test_the_fence_keeps_only_the_branches_it_has_room_for(snap: s.GitHubSnapshot) -> None:
    roomy = snap.model_copy(update={"labels": (*snap.labels, *_labels(MAX_START - 3))})
    fence, trimmed = g.fence_for(roomy)
    # 61 + security, one open draft: room for 1 branch, the most recently committed.
    assert len(fence.security) == MAX_START - 2
    assert len(fence.drafts) == 1
    assert fence.branches == ("Branch:experiment",)
    assert fence.dropped_branches == 1
    assert [br.name for br in trimmed.branches] == ["experiment"]
    assert {c.sha for c in trimmed.branch_commits} == set(trimmed.branches[0].commits)
    assert len(fence.starts) == MAX_START
    full = snap.model_copy(update={"labels": (*snap.labels, *_labels(MAX_START - 2))})
    fence, trimmed = g.fence_for(full)
    assert fence.branches == ()
    assert trimmed.branches == ()
    assert trimmed.branch_commits == ()
    world = b.build_world(b.without_strangers(trimmed), github_schema())
    assert not any(n.startswith("Branch:") for n in world.node_ids)
    assert len(world.workspace.nodes["Person"]) == 2  # Casey worked only on a branch left out
    rules = g.rules_for(world, fence)
    assert rules.contributor.scope.region.exclude is not None  # type: ignore[union-attr]
    assert len(rules.contributor.scope.region.exclude.start) == MAX_START  # type: ignore[union-attr]
    over = snap.model_copy(update={"labels": (*snap.labels, *_labels(MAX_START))})
    with pytest.raises(g.RuleError, match=r"65 security labels and 1 open draft pull requests"):
        g.fence_for(over)


def _without_exclude(text: str) -> str:
    return re.sub(r"\[region\.exclude\].*?\n\n", "", text, flags=re.S)


def _with_code_files(text: str) -> str:
    """The docs rule with the File label, walking TOUCHES both ways: from a commit that changed a
    document on to the code files it changed too."""
    out = text.replace('labels = ["ADR"', 'labels = ["File", "ADR"')
    return out.replace('TOUCHES    = "in"', 'TOUCHES    = "both"')


@pytest.mark.parametrize(
    ("role", "change", "problem"),
    [
        ("contributor", _without_exclude, "it holds a security label: Label:security"),
        ("docs", _with_code_files, "a File"),
        ("docs", lambda t: t.replace('FIXES      = "out"', 'FIXES      = "both"'), "tied to no document"),
        ("maintainer", lambda t: re.sub(r"depth = \d+", "depth = 1", t, count=1), "it misses"),
    ],
)
def test_a_rule_that_breaks_its_promise_fails_the_build(
    snap: s.GitHubSnapshot,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    role: str,
    change: Any,
    problem: str,
) -> None:
    honest = g.rules_for

    def wrong(world: Any, fence: g.Fence) -> g.Rules:
        rules = honest(world, fence)
        rule = rules.by_role[role]
        broken = dataclasses.replace(rule, text=change(rule.text))
        assert broken.text != rule.text
        return dataclasses.replace(rules, **{role: broken})  # type: ignore[arg-type]

    monkeypatch.setattr(g, "rules_for", wrong)
    wd = WorldDir(tmp_path / "w")
    with pytest.raises(BuildError, match=f"the {role} region .* breaks its rule: .*{re.escape(problem)}"):
        b.build(snap, wd, schema=github_schema(), embedder=HashEmbedder(DIMS))
    assert not wd.store.exists()
    assert not wd.scopes.exists()
    assert sorted(p.name for p in wd.root.iterdir()) == []


def test_a_repository_without_documents_gives_docs_the_repository_alone(snap: s.GitHubSnapshot) -> None:
    # No docs label anywhere: not in the listing and on no item (a label an item carries is a label).
    items = tuple(
        i.model_copy(update={"labels": tuple(n for n in i.labels if n != "documentation")})
        for i in snap.items
    )
    bare = snap.model_copy(
        update={
            "docs": (),
            "labels": tuple(x for x in snap.labels if x.name != "documentation"),
            "items": items,
        }
    )
    fence, trimmed = g.fence_for(bare)
    rules = g.rules_for(b.build_world(trimmed, github_schema()), fence)
    scope = rules.docs.scope
    assert scope.region is not None
    assert scope.region.start == (f"Repo:{REPO}",)
    assert scope.region.depth == 0
    assert "Repo" in scope.labels


# The grants and the command ----------------------------------------------------------------------------


@pytest.fixture
def cli_world(
    source: tuple[Path, dict[str, str]], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Path, Path, FakeUrlopen]:
    schema_file = tmp_path / "github-repo.schema.toml"
    schema_file.write_text(github_schema_text())
    monkeypatch.setattr(f, "CLONE_URL", str(source[0]))
    monkeypatch.setattr(b, "SCHEMA_FILE", schema_file)
    opener = FakeUrlopen()
    monkeypatch.setattr("urllib.request.urlopen", opener)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("GH_TOKEN", raising=False)
    return tmp_path / "worlds" / "acme" / "widget", tmp_path / "home", opener


def test_the_command_builds_a_world_with_its_grants(
    cli_world: tuple[Path, Path, FakeUrlopen], monkeypatch: pytest.MonkeyPatch
) -> None:
    folder, home, opener = cli_world
    monkeypatch.setenv("GITHUB_TOKEN", TOKEN)
    runner = CliRunner()
    args = ["world", "github", REPO, "--dir", str(folder), "--home", str(home)]
    done = runner.invoke(app, args)
    assert done.exit_code == 0, done.output
    out = done.output
    assert "(with a token, at most 1000 API calls, reserve 100)" in out
    assert "repo: public, default branch main" in out
    assert "api: 4 calls in all, 11 issues and pull requests, 4 labels, 3 releases" in out
    assert "snapshot: 5 commits, 11 issues and pull requests, 3 documents, 2 unmerged branches" in out
    assert "fence: 1 security label, 1 open draft pull request, 2 unmerged branches" in out
    assert re.search(r"contributor: region contributor@\w{12}, \d+ members; kept out: 2 Branch", out)
    assert [r.get_header("Authorization") for r in opener.requests] == [f"Bearer {TOKEN}"] * 4
    assert TOKEN not in out
    for path in [*folder.rglob("*"), *home.rglob("*")]:
        if path.is_file():
            assert TOKEN.encode() not in path.read_bytes(), path
    manifest = json.loads((folder / "manifest.json").read_text())
    assert manifest["source"]["authenticated"] is True
    assert set(manifest["seconds"]) >= {"clone", "api", "snapshot", "workspace", "store", "regions", "total"}
    assert sorted(p.name for p in (folder / "scopes").iterdir()) == [
        "contributor.toml",
        "docs.toml",
        "maintainer.toml",
    ]
    h = Home(home)
    for role in ROLES:
        scope = Scope.load(folder / "scopes" / f"{role}.toml")
        grant_path = h.grant_path(f"acme-widget-{role}", role, manifest["store"]["id"])
        assert f"grant {role}: {grant_path}" in out
        grant = Grant.load(grant_path)
        assert grant.region_id == scope.region_id == manifest["roles"][role]["region"]
        assert "brief" in grant.tools
        line = f"claude mcp add edgewise-acme-widget-{role} -- "
        assert line in out
        store = (folder / "store.rl").resolve()
        assert f"serve --home {home.resolve()} --store {store} --grant {grant_path.resolve()}" in out
    assert not list(folder.glob("*partial*"))

    # A rerun makes no request and builds nothing.
    opener.requests.clear()
    again = runner.invoke(app, [*args, "--no-grants"])
    assert again.exit_code == 0, again.output
    assert opener.requests == []
    assert "already holds the pinned commit" in again.output
    assert "was built from this snapshot; nothing to build" in again.output
    assert "grant " not in again.output

    # Another snapshot needs --overwrite, and leaves the snapshot file as it was until then.
    before = (folder / "snapshot.json").read_text()
    other = runner.invoke(app, [*args, "--max-commits", "2", "--no-grants"])
    assert other.exit_code == 1
    assert "pass --overwrite to replace it" in other.output
    assert (folder / "snapshot.json").read_text() == before
    replaced = runner.invoke(app, [*args, "--max-commits", "2", "--no-grants", "--overwrite"])
    assert replaced.exit_code == 0, replaced.output
    assert "2 commits (the newest of 5)" in replaced.output
    assert json.loads((folder / "manifest.json").read_text())["source"]["caps"]["commits"]["cut"] is True


def test_the_command_says_when_a_rerun_resumes(cli_world: tuple[Path, Path, FakeUrlopen]) -> None:
    folder, home, opener = cli_world
    # Spent until a time already past, so the rerun below may resume.
    opener.pages[ISSUES_URL] = base.Response(
        403, {"x-ratelimit-remaining": "0", "x-ratelimit-reset": "1600000000"}, b"{}"
    )
    done = CliRunner().invoke(app, ["world", "github", REPO, "--dir", str(folder), "--home", str(home)])
    assert done.exit_code == 1
    assert "rate limit is spent" in done.output
    assert "rerun after 2020-09-13T12:26:40Z to resume" in done.output
    assert "(unauthenticated, at most 50 API calls, reserve 5)" in done.output
    assert not (folder / "store.rl").exists()
    opener.pages[ISSUES_URL] = pages()[ISSUES_URL]
    opener.requests.clear()
    resumed = CliRunner().invoke(app, ["world", "github", REPO, "--dir", str(folder), "--no-grants"])
    assert resumed.exit_code == 0, resumed.output
    assert [r.full_url for r in opener.requests] == [ISSUES_URL, f"{API}/releases?per_page={base.PER_PAGE}"]


def test_the_command_refuses_a_name_that_is_no_repository(tmp_path: Path) -> None:
    done = CliRunner().invoke(app, ["world", "github", "not-a-repo", "--dir", str(tmp_path)])
    assert done.exit_code == 1
    assert "is not an owner/name repository" in done.output


# The fence fails closed ----------------------------------------------------------------------------------


def test_security_labels_include_compounds_and_compatible_spellings() -> None:
    for name in [
        "cybersecurity",
        "appsec",
        "infosec",
        "sec",
        "area/sec",
        "devsecops",
        "type: " + "".join(chr(ord(c) + 0xFEE0) for c in "security"),  # full-width "security"
        "exploit",
        "embargoed",
        "CWE-79",
        "Security \U0001f512",
    ]:
        assert g.is_security(name), name
    for name in ["second", "section", "secured", "insecure-defaults", "discover", "cvent"]:
        assert not g.is_security(name), name


def test_a_security_label_missing_from_the_listing_still_fences_its_items(
    snap: s.GitHubSnapshot, tmp_path: Path
) -> None:
    # Issue 7 carries "security", but the label listing (fetched before the label was made) lacks it.
    unlisted = snap.model_copy(update={"labels": tuple(x for x in snap.labels if x.name != "security")})
    assert any("security" in i.labels for i in unlisted.items)
    fence, _ = g.fence_for(unlisted)
    assert "Label:security" in fence.security
    built = b.build(unlisted, WorldDir(tmp_path / "w"), schema=github_schema(), embedder=HashEmbedder(DIMS))
    held = _members(built, "contributor")
    assert "Issue:7" not in held
    assert "Label:security" not in held
    assert "Issue:7" not in _members(built, "docs")


def test_the_check_reads_the_data_not_the_fence(
    snap: s.GitHubSnapshot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    honest = g.fence_for

    def blind(snap: s.GitHubSnapshot) -> tuple[g.Fence, s.GitHubSnapshot]:
        fence, trimmed = honest(snap)
        return dataclasses.replace(fence, security=(), drafts=()), trimmed

    monkeypatch.setattr(g, "fence_for", blind)
    wd = WorldDir(tmp_path / "w")
    with pytest.raises(BuildError, match=r"the contributor region .* breaks its rule: .*Label:security"):
        b.build(snap, wd, schema=github_schema(), embedder=HashEmbedder(DIMS))
    assert not wd.store.exists()


def test_a_repository_name_with_a_trailing_newline_is_refused() -> None:
    for bad in ["acme/widget\n", "../x", "acme/..", "./widget", "acme/widget/x"]:
        with pytest.raises(WorldError):
            check_repo(bad)
