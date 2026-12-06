"""Convert OpenAlex works into an Edgewise world: papers, the people who wrote them, venues, topics, and
the subfields that act as regions.

OpenAlex (https://openalex.org) is an open catalogue of the world's research, released under CC0. This
module reads works as OpenAlex returns them (the API's JSON, or the snapshot's ``part_*.gz`` JSON Lines),
or in the slim form ``normalize_work`` makes of them, and writes the canonical JSON graph
``edgewise import json`` reads, in two streaming passes. Memory is bounded by the id sets (about 1.5 GB at
1M works), never by the text.

What becomes what:

* ``Paper``: a work with a title and an abstract (the item; the text that gets embedded).
* ``Person``: an author with at least ``min_author_works`` works in the slice (a natural hub). Less
  prolific authors stay as names in ``Paper.authors``, so keyword search still finds them.
* ``Venue``: the journal, conference or repository a paper appeared in.
* ``Topic``: OpenAlex's topic of the paper; ``Project``: its subfield, the region a scope selects.
* ``CITES`` (paper to paper, only inside the slice), ``AUTHORED_BY``, ``PUBLISHED_IN``, ``IN_TOPIC``,
  ``IN_PROJECT``, ``PART_OF`` (topic to its subfield) and ``MEMBER_OF`` (person to each subfield they
  published in).

The output is deterministic: the same input files in the same name order give the same bytes. Rows are
written in input order and a repeated work is read once; ``manifest.json`` records the source, license,
selection and a SHA-256 for every input and output (its ``converted_at`` and ``run`` entries are the only
parts that differ between two runs).

    python -m edgewise.importers.realdata_openalex convert RAW_DIR --out OUT_DIR --field 17 --years 2018-2024
    python -m edgewise.importers.realdata_openalex stats OUT_DIR/graph.json
"""

from __future__ import annotations

import argparse
import contextlib
import gzip
import html
import json
import re
import resource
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
    "abstract_text",
    "clean_text",
    "convert",
    "graph_stats",
    "input_files",
    "iter_graph",
    "main",
    "normalize_work",
    "read_works",
    "sha256_file",
]

CONVERTER_VERSION = "1"
SLIM_VERSION = 1
SOURCE = {
    "name": "OpenAlex",
    "url": "https://openalex.org",
    "license": "CC0 1.0",
    "license_url": "https://creativecommons.org/publicdomain/zero/1.0/",
    "citation": "Priem, Piwowar and Orr (2022). OpenAlex: a fully-open index of scholarly works, authors, "
    "venues, institutions, and concepts. arXiv:2205.01833.",
}

# The schema the converter writes for. A copy sits in scripts/realdata/openalex.schema.toml (a test keeps
# the two equal).
SCHEMA_TOML = """\
# The schema of the OpenAlex world: papers, people, venues, topics, and subfields as regions.
# Written by edgewise.importers.realdata_openalex. Source: OpenAlex (CC0).
#
# Project is a subfield (the region a scope selects). Person is an author with several works in the
# slice. Paper.authors holds every author's name, so a keyword search finds people who have no node.

[store]
name = "OpenAlex world: research papers, authors, venues and subfields"
embedding_model = "BAAI/bge-small-en-v1.5"
embedding_dimensions = 384
analyzer = "english"

[labels.Project]
key = "key"
properties = { key = "string", name = "string", summary = "text" }
search = ["name", "summary"]
title = ["key", "name"]

[labels.Paper]
key = "id"
properties = { id = "string", title = "string", abstract = "text", authors = "text", year = "int", published = "datetime", doi = "string", venue = "string", citations = "int" }
embed = ["title", "abstract"]
search = ["title", "abstract", "authors"]
title = ["id", "title"]

[labels.Person]
key = "id"
properties = { id = "string", name = "string", orcid = "string", institution = "string", works = "int" }
search = ["name", "institution"]
title = ["id", "name"]

[labels.Venue]
key = "id"
properties = { id = "string", name = "string", kind = "string", publisher = "string", works = "int" }
search = ["name", "publisher"]
title = ["id", "name"]

[labels.Topic]
key = "id"
properties = { id = "string", name = "string", works = "int" }
search = ["name"]
title = ["id", "name"]

[relationships]
IN_PROJECT   = { from = ["Paper"], to = ["Project"] }
CITES        = { from = ["Paper"], to = ["Paper"] }
AUTHORED_BY  = { from = ["Paper"], to = ["Person"] }
PUBLISHED_IN = { from = ["Paper"], to = ["Venue"] }
IN_TOPIC     = { from = ["Paper"], to = ["Topic"] }
PART_OF      = { from = ["Topic"], to = ["Project"] }
MEMBER_OF    = { from = ["Person"], to = ["Project"] }
"""  # noqa: E501

ID_LETTER = {"Paper": "W", "Person": "A", "Venue": "S", "Topic": "T"}

# Short region keys for the subfields of Computer Science (field 17); any other subfield is "SF<id>".
SUBFIELD_CODES = {
    "1702": "AI",
    "1703": "THEORY",
    "1704": "GRAPHICS",
    "1705": "NETWORKS",
    "1706": "APPS",
    "1707": "VISION",
    "1708": "HARDWARE",
    "1709": "HCI",
    "1710": "INFOSYS",
    "1711": "SIGNAL",
    "1712": "SOFTWARE",
}

MAX_AUTHORS = 50  # authors kept per paper; a few physics-sized collaborations have thousands
MAX_NAMES = 25  # names written into Paper.authors before "and N more"
_ORCID = re.compile(r"\d{4}-\d{4}-\d{4}-\d{3}[\dX]")
_INLINE_TAG = re.compile(r"</?(?:i|b|u|em|strong|sub|sup|span|mml:[a-z]+|italic|bold)\b[^>]*>", re.IGNORECASE)
_ANY_TAG = re.compile(r"<[^>]*>")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u2028\u2029\ufffe\uffff]")
_SPACE = re.compile(r"\s+")
_ABSTRACT_LEAD = re.compile(r"^\s*abstract\s*[:.\-\u2013\u2014]?\s+(?=[A-Z0-9])", re.IGNORECASE)


# Reading works ---------------------------------------------------------------------------------------


def clean_text(value: Any) -> str:
    """One line of plain text: markup removed, entities decoded, control characters and runs of space gone."""
    if not isinstance(value, str):
        return ""
    text = _ANY_TAG.sub(" ", _INLINE_TAG.sub("", value))
    return _SPACE.sub(" ", _CONTROL.sub("", html.unescape(text))).strip()


def abstract_text(inverted: Any) -> str:
    """Rebuild an abstract from OpenAlex's inverted index ({word: [positions]})."""
    if not isinstance(inverted, dict) or not inverted:
        return ""
    slots: dict[int, str] = {}
    for word, positions in inverted.items():
        if isinstance(positions, list):
            for p in positions:
                if isinstance(p, int) and 0 <= p < 100_000:
                    slots[p] = word
    text = clean_text(" ".join(slots[p] for p in sorted(slots)))
    return _ABSTRACT_LEAD.sub("", text)


def _short(value: Any, prefix: str) -> str | None:
    """``https://openalex.org/W123`` to ``W123``; None when it is not an id of that kind."""
    if not isinstance(value, str):
        return None
    tail = value.rstrip("/").rsplit("/", 1)[-1]
    return tail if tail[:1] == prefix and tail[1:].isdigit() else None


def _number(value: Any) -> str | None:
    """``https://openalex.org/subfields/1704`` to ``1704``."""
    if not isinstance(value, str):
        return None
    tail = value.rstrip("/").rsplit("/", 1)[-1]
    return tail if tail.isdigit() else None


def normalize_work(record: dict[str, Any]) -> dict[str, Any] | None:
    """The slim form of one OpenAlex work: only what the world uses, ids shortened. None for a work with
    no id or no title. A work already in slim form comes back unchanged."""
    if record.get("v") == SLIM_VERSION:
        return record
    work_id = _short(record.get("id"), "W")
    title = clean_text(record.get("title") or record.get("display_name"))
    if work_id is None or not title:
        return None
    authors: list[list[str | None]] = []
    seen: set[str] = set()
    total_authors = 0
    for a in record.get("authorships") or []:
        author = a.get("author") or {}
        aid = _short(author.get("id"), "A")
        name = clean_text(author.get("display_name"))
        if aid is None or not name or aid in seen:
            continue
        seen.add(aid)
        total_authors += 1
        if len(authors) >= MAX_AUTHORS:
            continue
        orcid = None
        match = _ORCID.search(str(author.get("orcid") or ""))
        if match:
            orcid = match.group(0)
        institution = None
        for inst in a.get("institutions") or []:
            institution = clean_text(inst.get("display_name")) or None
            if institution:
                break
        authors.append([aid, name, orcid, institution])
    location = record.get("primary_location") or {}
    src = location.get("source") or {}
    sid = _short(src.get("id"), "S")
    source = None
    if sid and clean_text(src.get("display_name")):
        source = [
            sid,
            clean_text(src.get("display_name")),
            clean_text(src.get("type")) or None,
            clean_text(src.get("host_organization_name")) or None,
        ]
    topic = record.get("primary_topic") or {}
    tid = _short(topic.get("id"), "T")
    subfield = topic.get("subfield") or {}
    field = topic.get("field") or {}
    doi = str(record.get("doi") or "")
    return {
        "v": SLIM_VERSION,
        "id": work_id,
        "title": title,
        "abstract": abstract_text(record.get("abstract_inverted_index")),
        "year": record.get("publication_year") if isinstance(record.get("publication_year"), int) else None,
        "date": record.get("publication_date") if isinstance(record.get("publication_date"), str) else None,
        "type": record.get("type") if isinstance(record.get("type"), str) else None,
        "lang": record.get("language") if isinstance(record.get("language"), str) else None,
        "doi": doi.removeprefix("https://doi.org/") or None,
        "cited": record.get("cited_by_count") if isinstance(record.get("cited_by_count"), int) else 0,
        "retracted": bool(record.get("is_retracted")),
        "refs": [r for r in (_short(x, "W") for x in record.get("referenced_works") or []) if r],
        "authors": authors,
        "n_authors": total_authors,
        "source": source,
        "topic": [tid, clean_text(topic.get("display_name"))] if tid and topic.get("display_name") else None,
        "subfield": [_number(subfield.get("id")), clean_text(subfield.get("display_name"))]
        if _number(subfield.get("id"))
        else None,
        "field": [_number(field.get("id")), clean_text(field.get("display_name"))]
        if _number(field.get("id"))
        else None,
    }


@dataclass(frozen=True)
class Selection:
    """Which works enter the world. The defaults are the Computer Science slice the research note picks."""

    field: str | None = "17"  # OpenAlex field id; None keeps every field
    years: tuple[int, int] | None = (2018, 2024)
    types: tuple[str, ...] = ("article",)
    language: str | None = "en"
    min_abstract_words: int = 20
    max_abstract_words: int = 1500  # longer "abstracts" are full texts and are left out
    exclude_retracted: bool = True
    min_author_works: int = 3
    max_items: int | None = None  # the first N works that pass, in input order

    def accepts(self, work: dict[str, Any]) -> bool:
        if self.field is not None and (work["field"] or [None])[0] != self.field:
            return False
        if self.years is not None and (
            work["year"] is None or not self.years[0] <= work["year"] <= self.years[1]
        ):
            return False
        if self.types and work["type"] not in self.types:
            return False
        if self.language is not None and work["lang"] != self.language:
            return False
        if self.exclude_retracted and work["retracted"]:
            return False
        if work["subfield"] is None:
            return False
        return self.min_abstract_words <= len(work["abstract"].split()) <= self.max_abstract_words


def input_files(inputs: Sequence[str | Path]) -> list[Path]:
    """Every ``*.jsonl`` and ``*.jsonl.gz`` under the given files and folders, in name order."""
    found: list[Path] = []
    for item in inputs:
        p = Path(item)
        if p.is_dir():
            found += [
                f for f in p.rglob("*") if f.is_file() and f.name.endswith((".jsonl", ".jsonl.gz", ".gz"))
            ]
        elif p.is_file():
            found.append(p)
        else:
            raise ValueError(f"{p} is not a file or a folder")
    files = sorted(set(found), key=lambda f: f.as_posix())
    if not files:
        raise ValueError("no .jsonl or .jsonl.gz files found in the input")
    return files


def read_works(path: Path) -> Iterator[dict[str, Any]]:
    """Slim works from one file, skipping blank and unreadable lines."""
    opener = gzip.open if path.name.endswith(".gz") else open
    with opener(path, "rt", encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(record, dict) and (work := normalize_work(record)) is not None:
                yield work


# Writing -----------------------------------------------------------------------------------------------


def region_code(subfield_id: str) -> str:
    return SUBFIELD_CODES.get(subfield_id, f"SF{subfield_id}")


def _paper_row(w: dict[str, Any]) -> dict[str, Any]:
    names = [a[1] for a in w["authors"][:MAX_NAMES]]
    extra = w["n_authors"] - len(names)
    row: dict[str, Any] = {
        "id": w["id"],
        "title": w["title"],
        "abstract": w["abstract"],
        "authors": "; ".join(names) + (f"; and {extra} more" if extra > 0 else ""),
        "citations": w["cited"],
    }
    if not names:
        del row["authors"]
    if w["year"] is not None:
        row["year"] = w["year"]
    if w["date"] and re.fullmatch(r"\d{4}-\d{2}-\d{2}", w["date"]):
        row["published"] = w["date"] + "T00:00:00Z"
    if w["doi"]:
        row["doi"] = w["doi"]
    if w["source"]:
        row["venue"] = w["source"][1]
    return row


def convert(
    inputs: Sequence[str | Path],
    out_dir: str | Path,
    selection: Selection | None = None,
    *,
    progress: Callable[[str], None] | None = None,
    source_info: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Convert OpenAlex works to ``out_dir/graph.json`` (+ ``schema.toml``, ``manifest.json``).

    Two passes over the input: the first decides which works are in the slice and counts each author's
    works; the second writes rows and links, so a citation is kept only when both ends are in the slice.
    Returns the manifest."""
    sel = selection or Selection()
    files = input_files(inputs)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    say = progress or (lambda _msg: None)

    # Pass 1: the slice, and how many works each author has in it.
    selected: set[int] = set()
    author_works: Counter[int] = Counter()
    digests: dict[str, dict[str, Any]] = {}
    read = 0
    for path in files:
        for w in read_works(path):
            read += 1
            if sel.max_items is not None and len(selected) >= sel.max_items:
                continue
            wid = int(w["id"][1:])
            if wid in selected or not sel.accepts(w):
                continue
            selected.add(wid)
            for a in w["authors"]:
                author_works[int(a[0][1:])] += 1
        digests[path.name] = {"bytes": path.stat().st_size, "sha256": sha256_file(path)}
        say(f"pass 1: {path.name}: {len(selected):,} works so far ({read:,} read)")
    if not selected:
        raise ValueError("no work passed the selection; check the field, years and language")

    # Pass 2: rows and links.
    with tempfile.TemporaryDirectory(prefix="realdata-", dir=out) as tmp_name:
        tmp = Path(tmp_name)
        labels = {n: Part(tmp, f"node-{n}") for n in ("Paper", "Person", "Venue", "Topic", "Project")}
        rels = {
            n: Part(tmp, f"edge-{n}")
            for n in (
                "CITES",
                "AUTHORED_BY",
                "PUBLISHED_IN",
                "IN_TOPIC",
                "IN_PROJECT",
                "PART_OF",
                "MEMBER_OF",
            )
        }
        emitted: set[int] = set()
        people: set[int] = set()
        member: set[tuple[int, str]] = set()
        venues: dict[str, list[Any]] = {}  # id -> [name, kind, publisher, works]
        topics: dict[str, list[Any]] = {}  # id -> [name, subfield code, works]
        projects: dict[str, dict[str, Any]] = {}
        years: Counter[int] = Counter()
        for path in files:
            for w in read_works(path):
                wid = int(w["id"][1:])
                if wid not in selected or wid in emitted or not sel.accepts(w):
                    continue
                emitted.add(wid)
                paper = "Paper:" + w["id"]
                code = region_code(w["subfield"][0])
                labels["Paper"].write(_paper_row(w))
                rels["IN_PROJECT"].write([paper, "Project:" + code])
                proj = projects.setdefault(
                    code, {"name": w["subfield"][1], "field": (w["field"] or [None, ""])[1], "papers": 0}
                )
                proj["papers"] += 1
                if w["year"] is not None:
                    years[w["year"]] += 1
                for ref in sorted({int(r[1:]) for r in w["refs"]}):
                    if ref != wid and ref in selected:
                        rels["CITES"].write([paper, f"Paper:W{ref}"])
                for aid, name, orcid, institution in w["authors"]:
                    key = int(aid[1:])
                    if author_works[key] < sel.min_author_works:
                        continue
                    if key not in people:
                        people.add(key)
                        row: dict[str, Any] = {"id": aid, "name": name, "works": author_works[key]}
                        if orcid:
                            row["orcid"] = orcid
                        if institution:
                            row["institution"] = institution
                        labels["Person"].write(row)
                    rels["AUTHORED_BY"].write([paper, "Person:" + aid])
                    if (key, code) not in member:
                        member.add((key, code))
                        rels["MEMBER_OF"].write(["Person:" + aid, "Project:" + code])
                if w["source"]:
                    sid, sname, kind, publisher = w["source"]
                    entry = venues.setdefault(sid, [sname, kind, publisher, 0])
                    entry[3] += 1
                    rels["PUBLISHED_IN"].write([paper, "Venue:" + sid])
                if w["topic"]:
                    tid, tname = w["topic"]
                    tentry = topics.setdefault(tid, [tname, code, 0])
                    tentry[2] += 1
                    rels["IN_TOPIC"].write([paper, "Topic:" + tid])
            say(f"pass 2: {path.name}: {len(emitted):,} papers written")
        for sid in sorted(venues, key=lambda s: int(s[1:])):
            name, kind, publisher, works = venues[sid]
            row = {"id": sid, "name": name, "works": works}
            if kind:
                row["kind"] = kind
            if publisher:
                row["publisher"] = publisher
            labels["Venue"].write(row)
        for tid in sorted(topics, key=lambda s: int(s[1:])):
            tname, code, works = topics[tid]
            labels["Topic"].write({"id": tid, "name": tname, "works": works})
            rels["PART_OF"].write(["Topic:" + tid, "Project:" + code])
        span = f"{min(years)} to {max(years)}" if years else "no dates"
        for code in sorted(projects):
            p = projects[code]
            authors_here = sum(1 for _key, c in member if c == code)
            labels["Project"].write(
                {
                    "key": code,
                    "name": p["name"],
                    "summary": (
                        f"{p['name']}, a subfield of {p['field'] or 'OpenAlex'}: {p['papers']:,} papers "
                        f"published {span}, with {authors_here:,} authors who have "
                        f"{sel.min_author_works} or more papers in this world."
                    ),
                }
            )
        for part in (*labels.values(), *rels.values()):
            part.close()
        graph = out / "graph.json"
        assemble(graph, labels, rels)
        counts = {
            "nodes": {n: p.count for n, p in sorted(labels.items()) if p.count},
            "edges": {n: p.count for n, p in sorted(rels.items()) if p.count},
        }

    (out / "schema.toml").write_text(SCHEMA_TOML, encoding="utf-8", newline="\n")
    manifest = {
        "world": "openalex",
        "converter": {"module": "edgewise.importers.realdata_openalex", "version": CONVERTER_VERSION},
        "edgewise_version": __version__,
        "source": {**SOURCE, **(source_info or {})},
        "selection": asdict(sel),
        "inputs": [{"file": name, **digests[name]} for name in sorted(digests)],
        "works_read": read,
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


# Statistics ----------------------------------------------------------------------------------------------


def graph_stats(path: str | Path) -> dict[str, Any]:
    """Counts, degree distributions, text lengths and regions of a graph written by ``convert``, read back
    from the file (so it checks the converter's own counts)."""
    return _graph_stats(
        path,
        text=[("Paper", "abstract"), ("Paper", "title")],
        region_rel="IN_PROJECT",
        link_rel="CITES",
        id_letters=ID_LETTER,
    )


# Command line ------------------------------------------------------------------------------------------


def _years(text: str) -> tuple[int, int]:
    lo, _, hi = text.partition("-")
    return int(lo), int(hi or lo)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="realdata_openalex", description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    conv = sub.add_parser("convert", help="write graph.json, schema.toml and manifest.json")
    conv.add_argument("inputs", nargs="+", help="folders or .jsonl/.jsonl.gz files of OpenAlex works")
    conv.add_argument("--out", required=True, type=Path)
    conv.add_argument(
        "--field", default="17", help="OpenAlex field id (17 = Computer Science); 'any' keeps all"
    )
    conv.add_argument("--years", default="2018-2024", type=str, help="first-last publication year, or 'any'")
    conv.add_argument("--language", default="en", help="work language, or 'any'")
    conv.add_argument("--types", default="article", help="comma-separated work types, or 'any'")
    conv.add_argument("--min-abstract-words", type=int, default=20)
    conv.add_argument("--max-abstract-words", type=int, default=1500)
    conv.add_argument("--min-author-works", type=int, default=3)
    conv.add_argument("--max-items", type=int, default=None)
    stat = sub.add_parser("stats", help="print statistics of a converted graph.json as JSON")
    stat.add_argument("graph", type=Path)
    args = parser.parse_args(argv)

    if args.command == "stats":
        print(json.dumps(graph_stats(args.graph), indent=2))
        return 0
    sel = Selection(
        field=None if args.field == "any" else args.field,
        years=None if args.years == "any" else _years(args.years),
        types=() if args.types == "any" else tuple(t for t in args.types.split(",") if t),
        language=None if args.language == "any" else args.language,
        min_abstract_words=args.min_abstract_words,
        max_abstract_words=args.max_abstract_words,
        min_author_works=args.min_author_works,
        max_items=args.max_items,
    )
    info: dict[str, Any] = {}
    fetch_manifest = next(
        (Path(p) / "fetch-manifest.json" for p in args.inputs if (Path(p) / "fetch-manifest.json").is_file()),
        None,
    )
    if fetch_manifest is not None:
        with contextlib.suppress(OSError, json.JSONDecodeError):
            info["fetch"] = json.loads(fetch_manifest.read_text(encoding="utf-8"))
    manifest = convert(
        args.inputs, args.out, sel, progress=lambda m: print(m, file=sys.stderr), source_info=info
    )
    print(
        json.dumps(
            {"counts": manifest["counts"], "outputs": manifest["outputs"], "run": manifest["run"]}, indent=2
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
