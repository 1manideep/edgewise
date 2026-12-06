"""Convert Stack Exchange data dumps into an Edgewise world: questions, answers, the people who wrote
them, tags, and one region per site.

Stack Exchange publishes a dump of every site (https://archive.org/details/stackexchange), one 7z
archive per site holding Posts.xml, Users.xml, PostLinks.xml and more. Its content is licensed CC BY-SA
(each post names its version in ``ContentLicense``), which asks for attribution: every question and answer
here carries its author's name, its URL on the original site and its license, so a page built from this
world can show them. This module reads the archives (or folders of already extracted files) in streaming
passes, one site at a time, and writes the canonical JSON graph ``edgewise import json`` reads.

What becomes what:

* ``Question`` and ``Answer``: posts, with their text turned from HTML into plain text (the items).
* ``Person``: an author with at least ``min_author_posts`` posts on a site. One person is one node across
  sites when the dump gives the same network account, so a person can link two regions. Less prolific
  authors stay as a name on the post. Only the public display name, reputation and join date are kept.
* ``Tag``: a site's tag; ``Project``: the site, the region a scope selects.
* ``ANSWERS``, ``ACCEPTED_ANSWER``, ``AUTHORED_BY``, ``TAGGED``, ``DUPLICATE_OF`` and ``LINKS_TO``
  (question to question, from the dump's post links), ``IN_PROJECT``, ``PART_OF`` (tag to site) and
  ``MEMBER_OF`` (person to each site they are an author on).

Comments, votes, badges and history are left out. Output is deterministic: the same archives in the same
order give the same bytes; ``manifest.json`` records the source, license, selection and a SHA-256 for every
input and output.

    python -m edgewise.importers.realdata_stackexchange convert dba.stackexchange.com.7z ... --out OUT_DIR
    python -m edgewise.importers.realdata_stackexchange stats OUT_DIR/graph.json
"""

from __future__ import annotations

import argparse
import contextlib
import html
import json
import re
import resource
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .._version import __version__
from .realdata_common import Part, assemble, iter_graph, sha256_file
from .realdata_common import graph_stats as _graph_stats

__all__ = [
    "SCHEMA_TOML",
    "Selection",
    "convert",
    "graph_stats",
    "html_to_text",
    "iter_graph",
    "main",
    "open_member",
    "site_of",
]

CONVERTER_VERSION = "1"
SOURCE = {
    "name": "Stack Exchange data dump",
    "url": "https://archive.org/details/stackexchange",
    "license": "CC BY-SA (2.5, 3.0 or 4.0 per post, see Question.license and Answer.license)",
    "license_url": "https://creativecommons.org/licenses/by-sa/4.0/",
    "attribution": "Content from the Stack Exchange network. Every question and answer links to its original "
    "page (the url property) and names its author; derived data stays under CC BY-SA.",
}

SCHEMA_TOML = """\
# The schema of the Stack Exchange world: questions, answers, people, tags, and sites as regions.
# Written by edgewise.importers.realdata_stackexchange. Source: Stack Exchange data dumps (CC BY-SA).
#
# Project is a site (the region a scope selects). Person is an author with several posts on a site.
# Every post names its author and links to its original page, as the license asks.

[store]
name = "Stack Exchange world: questions and answers from several sites"
embedding_model = "BAAI/bge-small-en-v1.5"
embedding_dimensions = 384
analyzer = "english"

[labels.Project]
key = "key"
properties = { key = "string", name = "string", summary = "text" }
search = ["name", "summary"]
title = ["key", "name"]

[labels.Question]
key = "id"
properties = { id = "string", title = "string", body = "text", tags = "string", score = "int", views = "int", created = "datetime", answers = "int", author = "string", url = "string", license = "string" }
embed = ["title", "body"]
search = ["title", "body", "tags"]
title = ["id", "title"]

[labels.Answer]
key = "id"
properties = { id = "string", title = "string", body = "text", score = "int", created = "datetime", accepted = "bool", author = "string", url = "string", license = "string" }
embed = ["body"]
search = ["title", "body"]
title = ["id", "title"]

[labels.Person]
key = "id"
properties = { id = "string", name = "string", reputation = "int", joined = "datetime", posts = "int" }
search = ["name"]
title = ["id", "name"]

[labels.Tag]
key = "id"
properties = { id = "string", name = "string", site = "string", uses = "int" }
search = ["name"]
title = ["id", "name"]

[relationships]
IN_PROJECT      = { from = ["Question", "Answer"], to = ["Project"] }
ANSWERS         = { from = ["Answer"], to = ["Question"] }
ACCEPTED_ANSWER = { from = ["Question"], to = ["Answer"] }
AUTHORED_BY     = { from = ["Question", "Answer"], to = ["Person"] }
TAGGED          = { from = ["Question"], to = ["Tag"] }
DUPLICATE_OF    = { from = ["Question"], to = ["Question"] }
LINKS_TO        = { from = ["Question"], to = ["Question"] }
PART_OF         = { from = ["Tag"], to = ["Project"] }
MEMBER_OF       = { from = ["Person"], to = ["Project"] }
"""  # noqa: E501

ID_LETTER = {"Person": "a"}
SITE_TITLES = {
    "academia": "Academia",
    "apple": "Ask Different",
    "askubuntu": "Ask Ubuntu",
    "codereview": "Code Review",
    "cooking": "Seasoned Advice",
    "dba": "Database Administrators",
    "diy": "Home Improvement",
    "electronics": "Electrical Engineering",
    "english": "English Language and Usage",
    "gamedev": "Game Development",
    "gaming": "Arqade",
    "math": "Mathematics",
    "physics": "Physics",
    "security": "Information Security",
    "serverfault": "Server Fault",
    "softwareengineering": "Software Engineering",
    "stackoverflow": "Stack Overflow",
    "stats": "Cross Validated",
    "superuser": "Super User",
    "tex": "TeX and LaTeX",
    "travel": "Travel",
    "unix": "Unix and Linux",
    "workplace": "The Workplace",
}
MAX_BODY_CHARS = 20_000
_ATTR = re.compile(r'(\w+)="([^"]*)"')
_PRE = re.compile(r"<pre[^>]*>(.*?)</pre>", re.DOTALL)
_BREAK = re.compile(r"</p>|<br\s*/?>|</li>|</h[1-6]>|</blockquote>|</tr>|</ul>|</ol>", re.IGNORECASE)
_ITEM = re.compile(r"<li[^>]*>", re.IGNORECASE)
_TAG = re.compile(r"<[^>]*>")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u2028\u2029\ufffe\uffff]")
_BLANKS = re.compile(r"\n{3,}")
_TAG_NAME = re.compile(r"[^|<>]+")


# Reading a dump ------------------------------------------------------------------------------------------


def site_of(source: Path) -> tuple[str, str]:
    """(site key, domain) from a dump's name: ``unix.stackexchange.com.7z`` is ``("unix",
    "unix.stackexchange.com")``; a folder is named for its site the same way."""
    domain = source.name.removesuffix(".7z")
    key = domain
    for suffix in (".stackexchange.com", ".com", ".net", ".org"):
        if domain.endswith(suffix):
            key = domain.removesuffix(suffix)
            break
    return key.replace(".", "-"), domain


def _extractor() -> list[str]:
    for tool in ("bsdtar", "7zz", "7z", "7za"):
        found = shutil.which(tool)
        if found:
            return [found, "-xOf"] if tool == "bsdtar" else [found, "e", "-so"]
    raise ValueError("reading a .7z archive needs bsdtar (libarchive), 7zz, 7z or 7za on the PATH")


def open_member(source: Path, member: str) -> Iterator[str]:
    """The lines of one file inside a site's dump (a .7z archive or a folder of extracted files), without
    extracting it to disk. A missing file or an unreadable archive is an error."""
    if source.is_dir():
        path = source / member
        if not path.is_file():
            raise ValueError(f"{path} is missing")
        with path.open(encoding="utf-8", errors="replace") as f:
            yield from f
        return
    if not source.is_file():
        raise ValueError(f"{source} is not a file or a folder")
    command = [*_extractor(), str(source), member]
    proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)  # noqa: S603
    assert proc.stdout is not None
    try:
        for raw in proc.stdout:
            yield raw.decode("utf-8", errors="replace")
    finally:
        proc.stdout.close()
        if proc.poll() is None:
            proc.kill()
        proc.wait()
    if proc.returncode not in (0, -9):
        raise ValueError(f"{member} could not be read from {source.name}")


def rows(source: Path, member: str) -> Iterator[dict[str, str]]:
    """The attributes of every ``<row .../>`` of one XML file, still escaped (``unescape`` what you use)."""
    for line in open_member(source, member):
        if "<row " in line:
            yield dict(_ATTR.findall(line))


def unescape(value: str) -> str:
    return html.unescape(value) if "&" in value else value


def html_to_text(body: str) -> str:
    """A post's HTML as plain text: paragraphs and list items on their own lines, code blocks fenced, tags
    and entities gone."""
    parts = _PRE.split(body)  # even indexes are prose, odd indexes are the insides of <pre> blocks
    out: list[str] = []
    for i, part in enumerate(parts):
        if i % 2:
            code = html.unescape(_TAG.sub("", part)).strip("\n")
            out.append(f"\n```\n{code}\n```\n")
        else:
            text = _ITEM.sub("- ", _BREAK.sub("\n", part))
            text = html.unescape(_TAG.sub("", text))
            out.append("\n".join(" ".join(line.split()) for line in text.split("\n")))
    joined = _CONTROL.sub("", "\n".join(out))
    return _BLANKS.sub("\n\n", joined).strip()[:MAX_BODY_CHARS]


def iso(value: str | None) -> str | None:
    """A dump date (``2010-08-10T18:54:58.893``) as an ISO UTC date and time."""
    if not value or len(value) < 19:
        return None
    return value[:19] + "Z"


@dataclass(frozen=True)
class Selection:
    """Which posts enter the world."""

    min_score: int = 0  # posts scored below this are left out
    min_chars: int = 40  # posts whose HTML body is shorter are left out
    min_author_posts: int = 3  # posts on one site that make an author a Person
    max_questions_per_site: int | None = None  # the first N questions of a site (and their answers)


@dataclass
class _Site:
    """What the first pass learns about one site."""

    questions: set[int]
    answers: set[int]
    accepted: dict[int, int]  # answer id -> its question id, for answers marked accepted
    posts_by_user: Counter[int]


def _first_pass(source: Path, sel: Selection) -> _Site:
    site = _Site(set(), set(), {}, Counter())
    accepted_for: dict[int, int] = {}  # question id -> accepted answer id
    for r in rows(source, "Posts.xml"):
        kind = r.get("PostTypeId")
        pid = int(r["Id"])
        if kind == "1":
            if sel.max_questions_per_site is not None and len(site.questions) >= sel.max_questions_per_site:
                continue
            if (
                int(r.get("Score", 0)) < sel.min_score
                or not r.get("Title")
                or len(r.get("Body", "")) < sel.min_chars
            ):
                continue
            site.questions.add(pid)
            if "AcceptedAnswerId" in r:
                accepted_for[pid] = int(r["AcceptedAnswerId"])
        elif kind == "2":
            parent = int(r.get("ParentId", 0))
            if parent not in site.questions or int(r.get("Score", 0)) < sel.min_score:
                continue
            if len(r.get("Body", "")) < sel.min_chars:
                continue
            site.answers.add(pid)
        else:
            continue
        owner = r.get("OwnerUserId")
        if owner:
            site.posts_by_user[int(owner)] += 1
    site.accepted = {a: q for q, a in accepted_for.items() if a in site.answers}
    return site


def convert(
    inputs: Sequence[str | Path],
    out_dir: str | Path,
    selection: Selection | None = None,
    *,
    progress: Callable[[str], None] | None = None,
    delete_archives: bool = False,
    source_info: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Convert dumps (one .7z archive or folder per site, in the order given) to
    ``out_dir/graph.json`` (+ ``schema.toml``, ``manifest.json``). Returns the manifest.

    With ``delete_archives`` an archive is removed as soon as its site is written, so a long list of sites
    never needs more disk than one archive at a time."""
    sel = selection or Selection()
    sources = [Path(p) for p in inputs]
    if not sources:
        raise ValueError("no dumps given")
    keys = [site_of(s)[0] for s in sources]
    if len(set(keys)) != len(keys):
        raise ValueError("two inputs are the same site")
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    say = progress or (lambda _msg: None)
    digests: dict[str, dict[str, Any]] = {}
    with tempfile.TemporaryDirectory(prefix="realdata-", dir=out) as tmp_name:
        tmp = Path(tmp_name)
        labels = {n: Part(tmp, f"node-{n}") for n in ("Question", "Answer", "Person", "Tag", "Project")}
        rels = {
            n: Part(tmp, f"edge-{n}")
            for n in (
                "IN_PROJECT",
                "ANSWERS",
                "ACCEPTED_ANSWER",
                "AUTHORED_BY",
                "TAGGED",
                "DUPLICATE_OF",
                "LINKS_TO",
                "PART_OF",
                "MEMBER_OF",
            )
        }
        people: set[str] = set()
        for source, key in zip(sources, keys, strict=True):
            _convert_site(source, key, sel, labels, rels, people, say)
            if source.is_file():
                digests[source.name] = {"bytes": source.stat().st_size, "sha256": sha256_file(source)}
                if delete_archives:
                    source.unlink()
        for part in (*labels.values(), *rels.values()):
            part.close()
        assemble(out / "graph.json", labels, rels)
        counts = {
            "nodes": {n: p.count for n, p in sorted(labels.items()) if p.count},
            "edges": {n: p.count for n, p in sorted(rels.items()) if p.count},
        }
    (out / "schema.toml").write_text(SCHEMA_TOML, encoding="utf-8", newline="\n")
    manifest = {
        "world": "stackexchange",
        "converter": {"module": "edgewise.importers.realdata_stackexchange", "version": CONVERTER_VERSION},
        "edgewise_version": __version__,
        "source": {**SOURCE, **(source_info or {})},
        "selection": asdict(sel),
        "sites": keys,
        "inputs": [{"file": name, **digests[name]} for name in sorted(digests)],
        "counts": counts,
        "outputs": {
            name: {"bytes": (out / name).stat().st_size, "sha256": sha256_file(out / name)}
            for name in ("graph.json", "schema.toml")
        },
        "converted_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "run": {"peak_rss_mb": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 2**20)},
    }
    (out / "manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return manifest


def _convert_site(
    source: Path,
    key: str,
    sel: Selection,
    labels: dict[str, Part],
    rels: dict[str, Part],
    people: set[str],
    say: Callable[[str], None],
) -> None:
    domain = site_of(source)[1]
    base = "https://" + domain
    site = _first_pass(source, sel)
    say(f"{key}: {len(site.questions):,} questions, {len(site.answers):,} answers selected")
    project = "Project:" + key

    # Who wrote the posts: names for every author, nodes for the prolific ones.
    owners = set(site.posts_by_user)
    names: dict[int, tuple[str, int, str | None, str | None]] = {}
    for r in rows(source, "Users.xml"):
        uid = int(r["Id"])
        if uid in owners:
            names[uid] = (
                " ".join(unescape(r.get("DisplayName", "")).split()) or f"user {uid}",
                int(r.get("Reputation", 0)),
                iso(r.get("CreationDate")),
                r.get("AccountId"),
            )

    def person_key(uid: int) -> str:
        account = names[uid][3]
        return f"a{account}" if account and account.isdigit() else f"{key}-{uid}"

    members: set[str] = set()

    def author(r: dict[str, str], pid_node: str) -> str:
        owner = r.get("OwnerUserId")
        if not owner or int(owner) not in names:
            return " ".join(unescape(r.get("OwnerDisplayName", "")).split()) or "unknown"
        uid = int(owner)
        name, reputation, joined, _account = names[uid]
        if site.posts_by_user[uid] >= sel.min_author_posts:
            pkey = person_key(uid)
            if pkey not in people:
                people.add(pkey)
                row: dict[str, Any] = {
                    "id": pkey,
                    "name": name,
                    "reputation": reputation,
                    "posts": site.posts_by_user[uid],
                }
                if joined:
                    row["joined"] = joined
                labels["Person"].write(row)
            rels["AUTHORED_BY"].write([pid_node, "Person:" + pkey])
            if pkey not in members:
                members.add(pkey)
                rels["MEMBER_OF"].write(["Person:" + pkey, project])
        return name

    titles: dict[int, str] = {}
    tag_uses: Counter[str] = Counter()
    years: Counter[int] = Counter()
    for r in rows(source, "Posts.xml"):
        pid = int(r["Id"])
        kind = r.get("PostTypeId")
        if kind == "1" and pid in site.questions:
            node = f"Question:{key}/{pid}"
            title = " ".join(unescape(r["Title"]).split())
            body = html_to_text(unescape(r.get("Body", "")))
            titles[pid] = title
            row = {
                "id": f"{key}/{pid}",
                "title": title,
                "body": body,
                "score": int(r.get("Score", 0)),
                "views": int(r.get("ViewCount", 0)),
                "author": author(r, node),
                "url": f"{base}/q/{pid}",
            }
            if created := iso(r.get("CreationDate")):
                row["created"] = created
                years[int(created[:4])] += 1
            if r.get("ContentLicense"):
                row["license"] = r["ContentLicense"]
            tags = _TAG_NAME.findall(unescape(r.get("Tags", "")))
            row["tags"] = " ".join(tags)
            labels["Question"].write(row)
            rels["IN_PROJECT"].write([node, project])
            for tag in tags:
                tag_uses[tag] += 1
                rels["TAGGED"].write([node, f"Tag:{key}/{tag}"])
        elif kind == "2" and pid in site.answers:
            parent = int(r["ParentId"])
            if parent not in titles:
                continue
            body = html_to_text(unescape(r.get("Body", "")))
            node = f"Answer:{key}/{pid}"
            row = {
                "id": f"{key}/{pid}",
                "title": "Answer to: " + titles[parent],
                "body": body,
                "score": int(r.get("Score", 0)),
                "accepted": site.accepted.get(pid) == parent,
                "author": author(r, node),
                "url": f"{base}/a/{pid}",
            }
            if created := iso(r.get("CreationDate")):
                row["created"] = created
            if r.get("ContentLicense"):
                row["license"] = r["ContentLicense"]
            labels["Answer"].write(row)
            rels["IN_PROJECT"].write([node, project])
            rels["ANSWERS"].write([node, f"Question:{key}/{parent}"])
            if row["accepted"]:
                rels["ACCEPTED_ANSWER"].write([f"Question:{key}/{parent}", node])
    # Links between questions that are both in the world.
    seen: set[tuple[str, int, int]] = set()
    for r in rows(source, "PostLinks.xml"):
        a, b = int(r["PostId"]), int(r["RelatedPostId"])
        kind = {"1": "LINKS_TO", "3": "DUPLICATE_OF"}.get(r.get("LinkTypeId", ""))
        if kind and a != b and a in titles and b in titles and (kind, a, b) not in seen:
            seen.add((kind, a, b))
            rels[kind].write([f"Question:{key}/{a}", f"Question:{key}/{b}"])
    for tag in sorted(tag_uses):
        labels["Tag"].write({"id": f"{key}/{tag}", "name": tag, "site": key, "uses": tag_uses[tag]})
        rels["PART_OF"].write([f"Tag:{key}/{tag}", project])
    title = SITE_TITLES.get(key, key.replace("-", " ").title())
    span = f"{min(years)} to {max(years)}" if years else "no dates"
    labels["Project"].write(
        {
            "key": key,
            "name": f"{title} Stack Exchange",
            "summary": (
                f"{title}: a Stack Exchange question and answer site ({domain}). {len(titles):,} questions "
                f"asked {span}, with {len(site.answers):,} answers, from the public data dump (CC BY-SA)."
            ),
        }
    )
    say(f"{key}: written ({len(titles):,} questions, {len(tag_uses):,} tags)")


# Statistics ----------------------------------------------------------------------------------------------


def graph_stats(path: str | Path) -> dict[str, Any]:
    """Counts, degree distributions, text lengths and regions of a graph written by ``convert``, read back
    from the file."""
    return _graph_stats(
        path,
        text=[("Question", "title"), ("Question", "body"), ("Answer", "body")],
        region_rel="IN_PROJECT",
        link_rel="LINKS_TO",
        id_letters=ID_LETTER,
    )


# Command line --------------------------------------------------------------------------------------------


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="realdata_stackexchange", description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    conv = sub.add_parser("convert", help="write graph.json, schema.toml and manifest.json")
    conv.add_argument("inputs", nargs="+", help="one .7z dump (or folder of extracted files) per site")
    conv.add_argument("--out", required=True, type=Path)
    conv.add_argument("--min-score", type=int, default=0)
    conv.add_argument("--min-chars", type=int, default=40, help="shortest HTML body kept")
    conv.add_argument("--min-author-posts", type=int, default=3)
    conv.add_argument("--max-questions-per-site", type=int, default=None)
    conv.add_argument(
        "--delete-archives", action="store_true", help="remove each .7z once its site is written"
    )
    stat = sub.add_parser("stats", help="print statistics of a converted graph.json as JSON")
    stat.add_argument("graph", type=Path)
    args = parser.parse_args(argv)
    if args.command == "stats":
        print(json.dumps(graph_stats(args.graph), indent=2))
        return 0
    sel = Selection(
        min_score=args.min_score,
        min_chars=args.min_chars,
        min_author_posts=args.min_author_posts,
        max_questions_per_site=args.max_questions_per_site,
    )
    info: dict[str, Any] = {}
    fetch_manifest = Path(args.inputs[0]).parent / "fetch-manifest.json"
    if fetch_manifest.is_file():
        with contextlib.suppress(OSError, json.JSONDecodeError):
            info["fetch"] = json.loads(fetch_manifest.read_text(encoding="utf-8"))
    manifest = convert(
        args.inputs,
        args.out,
        sel,
        progress=lambda m: print(m, file=sys.stderr),
        delete_archives=args.delete_archives,
        source_info=info,
    )
    print(
        json.dumps(
            {"counts": manifest["counts"], "outputs": manifest["outputs"], "run": manifest["run"]}, indent=2
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
