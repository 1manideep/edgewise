"""The public demo workspace: a seeded, made-up, Pawl-like workspace around the story core in world.py.

``build_workspace(seed)`` is pure: the same seed always gives the same nodes and edges. ``write_store``
puts a workspace into a Relate store, and ``write_mirror`` writes the same graph as a folder of
markdown files that GitHub renders and ``edgewise import markdown`` reads back.

Filler never links to a story node (except to its own project and docs), so the public bench
questions keep exactly one right answer while keyword search still meets many similar tickets.
"""

from __future__ import annotations

import hashlib
import json
import random
import shutil
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from ..embed import Embedder
from ..graphio import Workspace, write_store
from ..importers.markdown import MIRROR_INDEX
from ..schema import Schema
from . import world

DEFAULT_SEED = 7
TICKETS_PER_PROJECT = 40
TOTAL_DECISIONS = 40
TOTAL_DOCS = 30
TOTAL_COMMITS = 80
START = datetime(2026, 9, 1, 8, 0, tzinfo=UTC)
END = datetime(2026, 11, 30, 18, 0, tzinfo=UTC)

TOPICS: dict[str, tuple[list[str], list[str]]] = {
    "QRY": (
        [
            "CSV export",
            "PDF report",
            "report scheduler",
            "job queue",
            "export email",
            "download link",
            "usage report",
            "audit log export",
            "report chart",
            "report filter",
            "export worker",
            "Excel export",
        ],
        [
            "is slow for large accounts",
            "shows the wrong totals",
            "misses the last row",
            "ignores the date filter",
            "fails for names with commas",
            "times out at the end of the month",
            "goes to the wrong address",
            "has no progress indicator",
            "uses the wrong time zone",
            "breaks on empty results",
            "retries forever",
            "loses the column order",
        ],
    ),
    "LNT": (
        [
            "sign in screen",
            "push notification",
            "offline cache",
            "settings screen",
            "photo upload",
            "note editor",
            "search bar",
            "fingerprint unlock",
            "app badge",
            "share sheet",
            "session token",
            "sync banner",
        ],
        [
            "crashes on older phones",
            "is slow to open",
            "loses its state after rotation",
            "shows a blank page offline",
            "ignores dark mode",
            "drains the battery",
            "fails on a slow network",
            "repeats after a reset",
            "has no accessibility label",
            "signs the user out",
            "shows stale data",
            "flickers on scroll",
        ],
    ),
    "TLY": (
        [
            "invoice PDF",
            "refund",
            "payment retry",
            "currency rounding",
            "tax line",
            "credit note",
            "billing email",
            "card update form",
            "proration",
            "dunning email",
            "receipt",
            "coupon",
        ],
        [
            "is wrong for annual plans",
            "rounds the wrong way",
            "is sent twice",
            "shows the wrong currency",
            "misses the VAT number",
            "fails for some cards",
            "is late by a day",
            "ignores the discount",
            "breaks on a plan change",
            "has the wrong due date",
            "charges the old price",
            "skips zero amounts",
        ],
    ),
}

# Filler pairs too close to a story ticket a bench question asks about. Leaving them out keeps every
# public question's answer unambiguous; the many other near misses stay in as distractors.
EXCLUDED = {
    ("settings screen", "ignores dark mode"),  # LNT-20, a "no answer" question
    ("payment retry", "is sent twice"),  # TLY-8
    ("refund", "rounds the wrong way"),  # TLY-2
    ("session token", "repeats after a reset"),  # LNT-4
    ("sign in screen", "repeats after a reset"),  # LNT-4
    ("report scheduler", "uses the wrong time zone"),  # QRY-20
}

BODIES = [
    "Seen by {who_count} customers this week. It started after the last release.",
    "Reported in support twice. Steps: open the {noun}, wait a minute, try again.",
    "Happens only for some accounts. Logs show nothing unusual around the {noun}.",
    "A customer sent a screenshot. The {noun} looks fine in staging.",
    "Low impact, but it confuses people every time it happens.",
    "Found while testing something else. Not urgent, but easy to reproduce.",
]
CHOICES = [
    "keep the current behavior and document it",
    "fix it in the next release",
    "put the change behind a feature flag first",
    "write a failing test before changing anything",
    "ship a small fix now and a full fix next month",
    "measure it for a week before deciding",
    "remove the option instead of fixing it",
    "ask support to collect two more examples first",
]
DOC_PARTS = [
    "This page explains how the {noun} works and what to check when it misbehaves.",
    "Owners: the {project} team. Last reviewed this quarter.",
    "Known limits are listed at the end. Ask in the team channel before changing them.",
]
COMMIT_VERBS = ["Fix", "Speed up", "Handle", "Guard", "Clean up", "Test"]
STATUSES = ["open", "open", "in progress", "in review", "done", "done", "backlog", "cancelled"]
PRIORITIES = ["highest", "high", "high", "medium", "medium", "medium", "low", "lowest"]


def _when(rng: random.Random, after: datetime = START, before: datetime = END) -> datetime:
    span = int((before - after).total_seconds())
    return (after + timedelta(seconds=rng.randrange(max(1, span)))).replace(second=0)


def _iso(d: datetime) -> str:
    return d.isoformat().replace("+00:00", "Z")


def _sha(seed: int, n: int, message: str) -> str:
    return hashlib.sha1(f"edgewise-demo:{seed}:{n}:{message}".encode(), usedforsecurity=False).hexdigest()[
        :10
    ]


def build_workspace(seed: int = DEFAULT_SEED) -> Workspace:
    rng = random.Random(seed)  # noqa: S311 - seeded made-up demo data, not security
    ws = Workspace()
    people = [p["handle"] for p in (*world.HUMANS, *world.AGENTS)]
    humans = [p["handle"] for p in world.HUMANS]

    for p in world.PROJECTS:
        ws.add("Project", dict(p))
    for p in (*world.HUMANS, *world.AGENTS):
        ws.add("Person", dict(p))

    # The story core.
    for t in world.TICKETS:
        props = dict(t["props"])
        ws.add("Ticket", props)
        key = props["key"]
        ws.link("IN_PROJECT", f"Ticket:{key}", f"Project:{key.split('-')[0]}")
        ws.link("REPORTED_BY", f"Ticket:{key}", f"Person:{t['reporter']}")
        if t["assignee"]:
            ws.link("ASSIGNED_TO", f"Ticket:{key}", f"Person:{t['assignee']}")
    for d in world.DECISIONS:
        ws.add("Decision", dict(d["props"]))
        ws.link("DECIDED_IN", f"Decision:{d['props']['id']}", f"Ticket:{d['in']}")
        ws.link("DECIDED_BY", f"Decision:{d['props']['id']}", f"Person:{d['by']}")
    for doc in world.DOCS:
        ws.add("Doc", {"path": doc["path"], "title": doc["title"], "body": doc["body"]})
        ws.link("IN_PROJECT", f"Doc:{doc['path']}", f"Project:{doc['project']}")
    for n, c in enumerate(world.COMMITS):
        sha = _sha(seed, n, c["message"])
        ws.add("Commit", {"sha": sha, "message": c["message"], "at": c["at"]})
        for key in c["fixes"]:
            ws.link("FIXES", f"Commit:{sha}", f"Ticket:{key}")
    for rel, pairs in world.EDGES.items():
        for a, b in pairs:
            ws.link(rel, a, b)

    # Filler tickets around the core.
    filler: dict[str, list[str]] = {}
    nouns_of: dict[str, str] = {}
    for p in world.PROJECTS:
        pk = p["key"]
        nouns, problems = TOPICS[pk]
        pairs = [(n, pr) for n in nouns for pr in problems if (n, pr) not in EXCLUDED]
        rng.shuffle(pairs)
        taken = {int(k.split("-")[1]) for k in world.STORY_TICKETS if k.startswith(pk + "-")}
        numbers = [i for i in range(1, TICKETS_PER_PROJECT + 1) if i not in taken]
        filler[pk] = []
        for number, (noun, problem) in zip(numbers, pairs, strict=False):
            key = f"{pk}-{number}"
            created = _when(rng, START, END - timedelta(days=5))
            updated = _when(rng, created, min(END, created + timedelta(days=40)))
            body = rng.choice(BODIES).format(noun=noun, who_count=rng.randint(2, 40))
            ws.add(
                "Ticket",
                {
                    "key": key,
                    "title": f"{noun[0].upper()}{noun[1:]} {problem}",
                    "body": body,
                    "status": rng.choice(STATUSES),
                    "priority": rng.choice(PRIORITIES),
                    "created": _iso(created),
                    "updated": _iso(updated),
                },
            )
            ws.link("IN_PROJECT", f"Ticket:{key}", f"Project:{pk}")
            ws.link("REPORTED_BY", f"Ticket:{key}", f"Person:{rng.choice(people)}")
            if rng.random() < 0.85:
                ws.link("ASSIGNED_TO", f"Ticket:{key}", f"Person:{rng.choice(people)}")
            filler[pk].append(key)
            nouns_of[key] = noun

    # Filler links, only between filler tickets of the same project. BLOCKS goes from a lower number to a
    # higher one, so there are chains but no cycles.
    for keys in filler.values():
        ordered = sorted(keys, key=lambda k: int(k.split("-")[1]))
        for _ in range(5):
            a, b = sorted(rng.sample(ordered, 2), key=lambda k: int(k.split("-")[1]))
            ws.link("BLOCKS", f"Ticket:{a}", f"Ticket:{b}")
        for _ in range(5):
            a, b = rng.sample(ordered, 2)
            ws.link("RELATES_TO", f"Ticket:{a}", f"Ticket:{b}")
        for _ in range(2):
            a, b = rng.sample(ordered, 2)
            ws.link("DUPLICATES", f"Ticket:{a}", f"Ticket:{b}")
    all_filler = [k for keys in filler.values() for k in keys]

    # Filler decisions, docs and commits.
    used_ids = {int(d["props"]["id"].split("-")[1]) for d in world.DECISIONS}
    free_ids = [i for i in range(1, 100) if i not in used_ids]
    for i in free_ids[: TOTAL_DECISIONS - len(world.DECISIONS)]:
        key = rng.choice(all_filler)
        did = f"D-{i:02d}"
        ws.add(
            "Decision",
            {
                "id": did,
                "text": f"For the {nouns_of[key]}, we {rng.choice(CHOICES)}.",
                "decided_at": _iso(_when(rng)),
            },
        )
        ws.link("DECIDED_IN", f"Decision:{did}", f"Ticket:{key}")
        ws.link("DECIDED_BY", f"Decision:{did}", f"Person:{rng.choice(humans)}")

    filler_docs: list[str] = []
    slots = [(p["key"], n) for p in world.PROJECTS for n in TOPICS[p["key"]][0]]
    rng.shuffle(slots)
    names = {p["key"]: p["name"] for p in world.PROJECTS}
    folders = {"QRY": "exports", "LNT": "mobile", "TLY": "billing"}
    for pk, noun in slots[: TOTAL_DOCS - len(world.DOCS)]:
        path = f"docs/{folders[pk]}/{noun.lower().replace(' ', '-')}.md"
        if path in world.STORY_DOCS:
            path = path.replace(".md", "-notes.md")
        body = " ".join(part.format(noun=noun, project=names[pk]) for part in DOC_PARTS)
        ws.add("Doc", {"path": path, "title": f"Notes on the {noun}", "body": body})
        ws.link("IN_PROJECT", f"Doc:{path}", f"Project:{pk}")
        filler_docs.append(path)
    for key in rng.sample(all_filler, 24):
        ws.link("REFERENCES", f"Ticket:{key}", f"Doc:{rng.choice(filler_docs)}")
    for _ in range(6):
        a, b = rng.sample(filler_docs, 2)
        ws.link("REFERENCES", f"Doc:{a}", f"Doc:{b}")

    for n in range(len(world.COMMITS), TOTAL_COMMITS):
        key = rng.choice(all_filler)
        message = f"{rng.choice(COMMIT_VERBS)} the {nouns_of[key]} ({key})"
        sha = _sha(seed, n, message)
        ws.add("Commit", {"sha": sha, "message": message, "at": _iso(_when(rng))})
        ws.link("FIXES", f"Commit:{sha}", f"Ticket:{key}")

    for rel in ws.edges:
        ws.edges[rel] = sorted(set(ws.edges[rel]))
    return ws


# Writing ---------------------------------------------------------------------------------------------


def file_name(node_id: str) -> str:
    label, _, key = node_id.partition(":")
    return f"{label}/{key.replace('/', '__').removesuffix('.md')}.md"


def write_mirror(data: dict[str, Any], folder: str | Path, schema: Schema) -> None:
    """One markdown file per node: front matter with every property (JSON values, so it reads back
    exactly), the text, and its links in both directions."""
    root = Path(folder)
    if root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True)
    out_links: dict[str, list[tuple[str, str]]] = {}
    in_links: dict[str, list[tuple[str, str]]] = {}
    for rel, pairs in data["edges"].items():
        for a, b in pairs:
            out_links.setdefault(a, []).append((rel, b))
            in_links.setdefault(b, []).append((rel, a))
    index = [
        "# Demo workspace",
        "",
        "Made-up data for the Edgewise demo. Every name and fact is invented (see ../NAMES.md).",
        "",
        MIRROR_INDEX,
        "",
    ]
    for label, rows in data["nodes"].items():
        spec = schema.label(label)
        (root / label).mkdir()
        index += [f"## {label} ({len(rows)})", ""]
        for row in rows:
            node_id = f"{label}:{row[spec.key]}"
            name = file_name(node_id)
            title = " ".join(str(row[p]) for p in spec.title if row.get(p)).split("\n")[0][:100]
            lines = ["---", f"_id: {json.dumps(node_id)}", f"_label: {json.dumps(label)}"]
            lines += [f"{k}: {json.dumps(v)}" for k, v in row.items()]
            lines += ["---", "", f"# {title}", ""]
            text = [str(row[p]) for p in spec.properties if spec.properties[p] == "text" and row.get(p)]
            lines += [*text, ""] if text else []
            links = [(rel, "->", other) for rel, other in sorted(out_links.get(node_id, []))]
            links += [(rel, "<-", other) for rel, other in sorted(in_links.get(node_id, []))]
            if links:
                lines += ["## Links", ""]
                lines += [f"- {rel} {arrow} [{other}](../{file_name(other)})" for rel, arrow, other in links]
                lines.append("")
            (root / name).write_text("\n".join(lines), encoding="utf-8")
            index.append(f"- [{title}]({name})")
        index.append("")
    (root / "README.md").write_text("\n".join(index), encoding="utf-8")


def generate(
    *,
    seed: int,
    out: str | Path,
    schema: Schema,
    embedder: Embedder,
    mirror: str | Path | None = None,
    overwrite: bool = False,
) -> dict[str, Any]:
    out_path = Path(out)
    if out_path.exists():
        if not overwrite:
            raise FileExistsError(f"{out_path} already exists; pass --overwrite to replace it")
        out_path.unlink()
    ws = build_workspace(seed)
    write_store(ws, out_path, schema, embedder, store_id=f"demo-seed-{seed}")
    data = ws.to_json(schema)
    if mirror is not None:
        write_mirror(data, mirror, schema)
    return data


def counts(data: dict[str, Any]) -> dict[str, dict[str, int]]:
    return {
        "nodes": {label: len(rows) for label, rows in data["nodes"].items()},
        "edges": {rel: len(pairs) for rel, pairs in data["edges"].items()},
    }


def all_names() -> Iterable[str]:
    yield from (p["name"] for p in world.PROJECTS)
    yield from (p["name"] for p in (*world.HUMANS, *world.AGENTS))
