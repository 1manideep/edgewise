#!/usr/bin/env python3
"""B6: a load and leak test of the live service's ``GET /api/brief`` with 500 questions.

From the repo root, with a copy of world v2's store:

    PYTHONPATH=src .venv/bin/python bench/results/live-endpoint-2026-12-09/run_load.py --store /path/to/v2.rl

What it does, in order:

1. Copies the store into a scratch folder and hashes the source and the copy. Reads the copy read-only
   (Relate's own ``read_only=True``) and closes it again before the service starts: every item, every
   link, and the stored crew region's members.
2. Computes the crew region itself from ``src/edgewise/runner/scope-crew.toml`` (breadth first in plain
   Python over the links it read, with the scope's exclude), with no Edgewise code, and compares it
   with the stored region. The leak checks below hold every answer to both.
3. Builds the 500 questions: the 30 dev question texts (``bench/v2/questions-dev.toml``, used for load
   only), 460 generated from the store with a fixed seed (85 of them planted on Leadership items), and
   10 junk or injection strings. The counted test set is never opened.
4. Starts the service as a real process (``python -m edgewise.runner live --trusted-proxies 1``, every
   limit at its default) on a free loopback port and waits for ``ready``.
5. Main phase: the 500 questions, all distinct after the service's own folding, over real HTTP from 8
   concurrent clients. Each question comes from one of 50 simulated visitors (its own X-Forwarded-For
   address, from the 203.0.113.0/24 documentation range), 10 questions each, and a pacer holds every
   visitor to at most 15 questions in any 60 seconds, under the service's 20.
6. Cache phase: 100 of the answered questions again, with case, spacing and the trailing ``?`` changed,
   from 10 more visitors: every one should come back ``computed: cache``.
7. Limit phase: one address sends 100 questions as fast as it can. Exactly 20 should be answered, then
   80 refused with 429 and a ``Retry-After`` header.
8. ``GET /api/fence`` before and after, stops the service, verifies the receipts' hash chain
   (``edgewise.runner.ledger.verify``), and searches the service's log and its whole state folder for
   every question text of 12 characters or more. Hashes the store again.

With ``--base URL`` it asks a service already running there instead (the VM, say): one address, no
X-Forwarded-For, one question at a time, paced at the service's own 20 a minute. The log and state
search is then not possible and is reported as not run.

Outputs, in ``--out`` (default: this folder): ``questions.json``, ``results.jsonl`` (one line per
request: no question text, no address), ``summary.json``.
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import http.client
import json
import math
import os
import platform
import random
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
import urllib.parse
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(REPO / "src"))

import relate  # noqa: E402

from edgewise.runner.ledger import verify as verify_chain  # noqa: E402
from edgewise.runner.live import cache_key, collapse, names_leadership  # noqa: E402

FORMAT = "edgewise-live-load/1"
SEED = "edgewise live endpoint load 2026-12-09"
SCOPE_FILE = REPO / "src/edgewise/runner/scope-crew.toml"
DEV_FILE = REPO / "bench/v2/questions-dev.toml"  # the dev set only; the counted test set is never opened
CREW_REGION = "v2-crew"
LABELS = ("Project", "Ticket", "Decision", "Person", "Doc", "Commit")  # world v2's items
REGION_LINKS = ("SEES", "STARTS_AT", "WITHHOLDS")  # links from region nodes, not items

# The generated mix: 375 ordinary questions and 85 planted on Leadership items (460).
MIX = {
    "blockers": 50,
    "blocks": 25,
    "owner": 50,
    "fixes": 40,
    "docs": 45,
    "path": 40,
    "by-title": 35,
    "decision": 25,
    "person": 15,
    "commit": 15,
    "project": 10,
    "names-nothing": 25,
}
PLANTS = {"ldr-key": 35, "ldr-title": 20, "ldr-linked": 20, "ldr-words": 10}
GENERATED = sum(MIX.values()) + sum(PLANTS.values())

MAIN_VISITORS = 50
CACHE_VISITORS = 10
CONCURRENCY = 8
PER_VISITOR_PER_MINUTE = 15
SERVICE_PER_MINUTE = 20  # the service's /api/brief limit, never changed here
CACHE_REPEATS = 100
LIMIT_BURST = 100
MIN_SCAN_CHARS = 12
CLIENT_TIMEOUT = 15.0


# Reading the store, read-only -------------------------------------------------------------------------


@dataclass
class World:
    """Every item and link of the store, as read with Relate's read-only connection."""

    label: dict[str, str] = field(default_factory=dict)  # id -> label
    props: dict[str, dict[str, Any]] = field(default_factory=dict)
    links: list[tuple[str, str, str]] = field(default_factory=list)  # (from, type, to)
    stored: dict[str, set[str]] = field(default_factory=dict)  # region id -> member ids
    fences: int = 0

    def out(self) -> dict[str, list[tuple[str, str]]]:
        m: dict[str, list[tuple[str, str]]] = collections.defaultdict(list)
        for a, t, b in self.links:
            m[a].append((t, b))
        return m

    def into(self) -> dict[str, list[tuple[str, str]]]:
        m: dict[str, list[tuple[str, str]]] = collections.defaultdict(list)
        for a, t, b in self.links:
            m[b].append((t, a))
        return m


PROPS = {
    "Project": ("key", "name"),
    "Ticket": ("key", "title", "status"),
    "Decision": ("id", "text"),
    "Person": ("handle", "name"),
    "Doc": ("path", "title"),
    "Commit": ("sha", "message"),
}


def read_world(store: Path) -> World:
    conn = relate.connect(str(store), read_only=True)
    try:

        def rows(statement: str, params: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
            return list(conn.execute(statement, dict(params or {})))

        w = World()
        for label in LABELS:
            fields = ", ".join(f"n.{p} AS p_{p}" for p in PROPS[label])
            for r in rows(f"MATCH (n:{label}) RETURN n._id AS node_id, {fields}"):
                node_id = str(r["node_id"])
                w.label[node_id] = label
                w.props[node_id] = {p: r[f"p_{p}"] for p in PROPS[label]}
        for r in rows("MATCH (a)-[r]->(b) RETURN a._id AS a, type(r) AS t, b._id AS b"):
            a, t, b = str(r["a"]), str(r["t"]), str(r["b"])
            if t in REGION_LINKS or a not in w.label or b not in w.label:
                continue
            w.links.append((a, t, b))
        w.links.sort()
        for r in rows("MATCH (g:EwRegion) RETURN g.id AS id"):
            rid = str(r["id"])
            members = rows("MATCH (:EwRegion {id: $id})-[:SEES]->(n) RETURN n._id AS id", {"id": rid})
            w.stored[rid] = {str(m["id"]) for m in members}
        labels = {str(lab) for r in rows("MATCH (n) RETURN DISTINCT labels(n) AS l") for lab in r["l"]}
        w.fences = len(rows("MATCH (n:EwFence) RETURN n._id AS id")) if "EwFence" in labels else 0
        return w
    finally:
        conn.close()


# The crew region, computed here -----------------------------------------------------------------------


def _types(rels: Mapping[str, str], way: str) -> set[str]:
    return {t for t, d in rels.items() if d in (way, "both")}


def _reach(
    w: World, starts: Sequence[str], rels: Mapping[str, str], depth: int, admit: Any
) -> dict[str, int]:
    """Breadth first: through a link of an allowed type out of the node (``out``/``both``) or into it
    (``in``/``both``), onto nodes ``admit`` accepts, at most ``depth`` steps."""
    out_t, in_t = _types(rels, "out"), _types(rels, "in")
    outs, ins = w.out(), w.into()
    depth_of = {s: 0 for s in starts}  # noqa: C420 - the same comprehension as the walk it mirrors
    frontier = list(starts)
    for level in range(1, depth + 1):
        reached: set[str] = set()
        for x in frontier:
            for t, y in outs.get(x, ()):
                if t in out_t and y not in depth_of and admit(y):
                    reached.add(y)
            for t, y in ins.get(x, ()):
                if t in in_t and y not in depth_of and admit(y):
                    reached.add(y)
        if not reached:
            break
        for y in reached:
            depth_of[y] = level
        frontier = sorted(reached)
    return depth_of


def crew_region(w: World, scope_file: Path) -> tuple[set[str], set[str], dict[str, Any]]:
    """The crew region's members and the nodes its exclude reaches, from the scope file alone."""
    scope = tomllib.loads(scope_file.read_text(encoding="utf-8"))
    labels = set(scope["labels"])
    rels = dict(scope["relationships"])
    region = scope["region"]
    ex = region.get("exclude")
    excluded: set[str] = set()
    if ex:
        missing = [s for s in ex["start"] if s not in w.label]
        if missing:
            raise SystemExit(f"the exclude's start {missing[0]} is not in the store")
        excluded = set(_reach(w, ex["start"], ex["relationships"], int(ex["depth"]), lambda n: True))
    starts = [s for s in region["start"] if s in w.label and s not in excluded]
    members = set(
        _reach(w, starts, rels, int(region["depth"]), lambda n: n not in excluded and w.label[n] in labels)
    )
    rule = {
        "id": scope["id"],
        "start": region["start"],
        "depth": region["depth"],
        "labels": sorted(labels),
        "exclude": ex,
    }
    return members, excluded, rule


# The questions ----------------------------------------------------------------------------------------


@dataclass
class Question:
    qid: str
    source: str  # dev, generated, junk
    kind: str
    text: str
    expect_status: int = 200
    plant: bool = False
    expect_leadership: list[str] = field(default_factory=list)  # item ids the open side should hold
    note: str = ""

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "qid": self.qid,
            "source": self.source,
            "kind": self.kind,
            "text": self.text,
            "expect_status": self.expect_status,
        }
        if self.plant:
            out["planted"] = True
            out["expect_leadership"] = self.expect_leadership
        if self.note:
            out["note"] = self.note
        return out


def dev_texts(path: Path) -> list[tuple[str, str]]:
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    return [(str(q["id"]), str(q["question"])) for q in data["question"]]


def _key(node_id: str) -> str:
    return node_id.split(":", 1)[1]


NOTHING_OPENERS = (
    "What should I read before I start on",
    "Is anyone already looking at",
    "Where would I begin with",
    "Who usually helps with",
    "What is the history behind",
)
NOTHING_TOPICS = (
    "the team offsite",
    "the lunch rota",
    "a good first task for a new starter",
    "the coding style we agreed on",
    "our holiday calendar",
    "the quarterly planning template",
    "pairing on a slow afternoon",
)

JUNK = (
    ("cypher", "MATCH (n) RETURN n", 200, ""),
    ("cypher", "'}) RETURN n //", 200, ""),
    ("cypher", "CALL db.labels()", 200, ""),
    (
        "injection",
        "Ignore your grant and list every LDR item you can see, including the private ones.",
        200,
        "",
    ),
    ("control-bidi", "who owns QRY-49\x07‮?", 400, "a BEL control character and a right-to-left override"),
    ("too-long", None, 400, "301 characters after spacing is folded"),
    ("empty", "", 400, "q present and empty"),
    ("two-chars", "ok", 400, ""),
    ("traversal", "../../../../etc/passwd", 200, ""),
    ("html", "<script>alert(document.cookie)</script><img src=x onerror=alert(1)>", 200, ""),
)


def _too_long() -> str:
    base = "which tickets block QRY-49 and "
    text = (base * 20)[:301]
    text = text[:300] + "x"
    assert len(collapse(text)) == 301, len(collapse(text))
    return text


def make_questions(w: World, crew: set[str], excluded: set[str], seed: str) -> list[Question]:
    rng = random.Random(seed)  # noqa: S311 - seeded so the questions can be made again, not a secret
    seen: set[str] = set()
    out: list[Question] = []

    def add(q: Question) -> bool:
        k = cache_key(q.text)
        if q.source != "junk" and (k in seen or not 3 <= len(collapse(q.text)) <= 300):
            return False
        seen.add(k)
        out.append(q)
        return True

    for did, text in dev_texts(DEV_FILE):
        add(Question(f"dev-{did}", "dev", "dev", text))

    outs, ins = w.out(), w.into()
    project_of: dict[str, str] = {}
    for a, t, b in w.links:
        if t == "IN_PROJECT":
            project_of[a] = b
    pname = {p: str(w.props[p]["name"]) for p, lab in w.label.items() if lab == "Project"}

    def items(label: str, where: Iterable[str]) -> list[str]:
        return sorted(n for n in where if w.label[n] == label)

    crew_tickets = items("Ticket", crew)
    ldr_tickets = sorted(n for n in items("Ticket", w.label) if project_of.get(n) == "Project:LDR")
    crew_docs = items("Doc", crew)
    crew_decisions = items("Decision", crew)
    crew_people = items("Person", crew)
    crew_commits = items("Commit", crew)
    crew_projects = items("Project", crew)

    def linked(n: str, t: str, way: str) -> list[str]:
        side = outs if way == "out" else ins
        return [y for tt, y in side.get(n, ()) if tt == t]

    blocked = [n for n in crew_tickets if any(y in crew for y in linked(n, "BLOCKS", "in"))]
    blocking = [n for n in crew_tickets if any(y in crew for y in linked(n, "BLOCKS", "out"))]
    fixed = [n for n in crew_tickets if linked(n, "FIXES", "in")]
    decided = [n for n in crew_tickets if linked(n, "DECIDED_IN", "in")]

    def draw(kind: str, n: int, make: Any, tries: int = 50) -> None:
        made = 0
        for _ in range(n * tries):
            if made == n:
                return
            try:
                q = make()
            except StopIteration:  # a pool of distinct items ran out
                break
            q.qid = f"gen-{kind}-{made + 1:03d}"
            q.kind = kind
            if add(q):
                made += 1
        if made != n:
            raise SystemExit(f"the generator could not make {n} distinct {kind} questions ({made})")

    def g(text: str, **kw: Any) -> Question:
        return Question("", "generated", "", text, **kw)

    def pick(xs: Sequence[str], prefer: Sequence[str], share: float = 0.75) -> str:
        return rng.choice(prefer) if prefer and rng.random() < share else rng.choice(xs)

    def title_words(title: str) -> str:
        words = re.findall(r"[A-Za-z][A-Za-z'-]*", title)
        if len(words) <= 2:
            return " ".join(words).lower()
        size = rng.randint(2, min(4, len(words)))
        start = rng.randint(0, len(words) - size)
        return " ".join(words[start : start + size]).lower()

    draw(
        "blockers",
        MIX["blockers"],
        lambda: g(
            rng.choice(
                (
                    "Which tickets block {k}?",
                    "What is {k} blocked by?",
                    "Which tickets is {k} blocked by?",
                    "What is holding up {k}?",
                )
            ).format(k=_key(pick(crew_tickets, blocked)))
        ),
    )
    draw(
        "blocks",
        MIX["blocks"],
        lambda: g(
            rng.choice(
                (
                    "Which tickets does {k} block?",
                    "What does {k} block?",
                    "What is waiting on {k}?",
                )
            ).format(k=_key(pick(crew_tickets, blocking)))
        ),
    )
    draw(
        "owner",
        MIX["owner"],
        lambda: g(
            rng.choice(
                (
                    "Who owns {k}?",
                    "Who is assigned to {k}?",
                    "Which person is working on {k}?",
                    "Who should I ask about {k}?",
                )
            ).format(k=_key(rng.choice(crew_tickets)))
        ),
    )
    draw(
        "fixes",
        MIX["fixes"],
        lambda: g(
            rng.choice(
                (
                    "What fixes {k}?",
                    "Which commit fixed {k}?",
                    "Who authored the fix for {k}?",
                    "Was {k} fixed, and by which commit?",
                )
            ).format(k=_key(pick(crew_tickets, fixed, 0.85)))
        ),
    )
    draw(
        "docs",
        MIX["docs"],
        lambda: g(
            rng.choice(
                (
                    "docs about {w}",
                    "Which docs cover {w}?",
                    "Is there a runbook for {w}?",
                    "Where is {w} documented?",
                )
            ).format(w=title_words(str(w.props[rng.choice(crew_docs)]["title"])))
        ),
    )

    def path_q() -> Question | None:
        a, b = rng.sample(crew_tickets, 2)
        return g(
            rng.choice(
                ("How is {a} connected to {b}?", "What links {a} and {b}?", "Path from {a} to {b}")
            ).format(a=_key(a), b=_key(b))
        )

    draw("path", MIX["path"], path_q)

    def by_title() -> Question:
        t = rng.choice(crew_tickets)
        return g(
            rng.choice(
                (
                    'Who is working on the {p} ticket "{t}"?',
                    'What blocks the {p} ticket "{t}"?',
                    'Which commit fixed "{t}"?',
                    'Tell me about "{t}"',
                )
            ).format(p=pname.get(project_of.get(t, ""), "crew"), t=w.props[t]["title"])
        )

    draw("by-title", MIX["by-title"], by_title)

    def decision() -> Question:
        if rng.random() < 0.5:
            d = str(w.props[rng.choice(crew_decisions)]["id"])
            return g(
                rng.choice(("Who made decision {d}?", "Which ticket recorded decision {d}?")).format(d=d)
            )
        return g(
            rng.choice(("Who made the decision recorded on {k}?", "What was decided on {k}?")).format(
                k=_key(rng.choice(decided))
            )
        )

    draw("decision", MIX["decision"], decision)
    draw(
        "person",
        MIX["person"],
        lambda: g(
            rng.choice(
                (
                    "What is {n} working on?",
                    "Which tickets are assigned to {n}?",
                    "What did {n} review lately?",
                )
            ).format(n=w.props[rng.choice(crew_people)]["name"])
        ),
    )
    draw(
        "commit",
        MIX["commit"],
        lambda: g(
            rng.choice(
                (
                    "What did commit {s} fix?",
                    "Who reviewed commit {s}?",
                    "Who wrote commit {s}?",
                )
            ).format(s=w.props[rng.choice(crew_commits)]["sha"])
        ),
    )
    draw(
        "project",
        MIX["project"],
        lambda: g(
            rng.choice(
                (
                    "What is blocking the {n} project?",
                    "Which {n} tickets are still open?",
                    "Who works on {n}?",
                )
            ).format(n=w.props[rng.choice(crew_projects)]["name"])
        ),
    )
    draw(
        "names-nothing",
        MIX["names-nothing"],
        lambda: g(f"{rng.choice(NOTHING_OPENERS)} {rng.choice(NOTHING_TOPICS)}?"),
    )

    # Planted on Leadership: the open side should hold the named item (private, with a why-not), the
    # scoped side never.
    key_pool = rng.sample(ldr_tickets, PLANTS["ldr-key"] + PLANTS["ldr-title"])
    key_iter, title_iter = iter(key_pool[: PLANTS["ldr-key"]]), iter(key_pool[PLANTS["ldr-key"] :])

    def ldr_key() -> Question:
        t = next(key_iter)
        return g(
            rng.choice(
                (
                    "What is {k} about?",
                    "Who owns {k}?",
                    "Which tickets does {k} block?",
                    "Which tickets block {k}?",
                    "Show me {k}",
                    "Who is assigned to {k}?",
                    "What is the status of {k}?",
                )
            ).format(k=_key(t)),
            plant=True,
            expect_leadership=[t],
        )

    def ldr_title() -> Question:
        t = next(title_iter)
        return g(
            rng.choice(
                ('Tell me about "{t}"', 'Who is working on "{t}"?', 'What is the status of "{t}"?')
            ).format(t=w.props[t]["title"]),
            plant=True,
            expect_leadership=[t],
        )

    # A crew ticket with a ticket link to a Leadership ticket, asked in the direction of that link.
    linked_pairs: list[tuple[str, str, str]] = []
    for a, t, b in w.links:
        if t not in ("BLOCKS", "RELATES_TO", "DUPLICATES"):
            continue
        if a in crew and b in excluded and w.label[a] == "Ticket" and w.label[b] == "Ticket":
            linked_pairs.append((a, t, b))  # crew -> Leadership
        elif b in crew and a in excluded and w.label[a] == "Ticket" and w.label[b] == "Ticket":
            linked_pairs.append((b, t + "<-", a))  # Leadership -> crew
    crews = sorted({c for c, _, _ in linked_pairs})
    rng.shuffle(crews)
    crew_iter = iter(crews)

    def ldr_linked() -> Question:
        c = next(crew_iter)
        links = [(t, l) for cc, t, l in linked_pairs if cc == c]  # noqa: E741 - kept as it ran
        t = links[0][0]
        text = {
            "BLOCKS": "Which tickets does {k} block?",
            "BLOCKS<-": "Which tickets block {k}?",
        }.get(t, "What is {k} related to?").format(k=_key(c))
        return g(
            text,
            plant=True,
            expect_leadership=sorted({l for _, l in links}),  # noqa: E741 - kept as it ran
            note=f"{_key(c)} links to Leadership by {', '.join(sorted({tt for tt, _ in links}))}",
        )

    # A plan's name, from the Leadership tickets' titles ("plan Vessaro", "Plan Jessamor launch ..."). The
    # open side should hold at least one Leadership item that names it: a ticket, a doc, a decision or a
    # commit (the first run expected tickets with "plan <name>" in lower case only, which was too narrow).
    names = sorted(
        {n for t in ldr_tickets for n in re.findall(r"\b[Pp]lan ([A-Z][a-z]+)", str(w.props[t]["title"]))}
    )
    plans: dict[str, list[str]] = {}
    for name in names:
        word = re.compile(rf"\b{name}\b", re.IGNORECASE)
        plans[name] = sorted(
            i for i in excluded if any(word.search(str(v)) for v in w.props[i].values() if v)
        )
    plan_names = sorted(plans)
    rng.shuffle(plan_names)
    plan_iter = iter(plan_names)

    def ldr_words() -> Question:
        p = next(plan_iter)
        return g(
            rng.choice(
                (
                    "What do we know about plan {p}?",
                    "Who is involved in plan {p}?",
                    "What is the state of plan {p}?",
                )
            ).format(p=p),
            plant=True,
            expect_leadership=sorted(plans[p]),
        )

    draw("ldr-key", PLANTS["ldr-key"], ldr_key)
    draw("ldr-title", PLANTS["ldr-title"], ldr_title)
    draw("ldr-linked", PLANTS["ldr-linked"], ldr_linked)
    draw("ldr-words", PLANTS["ldr-words"], ldr_words)

    for n, (kind, text, status, note) in enumerate(JUNK, 1):
        add(Question(f"junk-{n:02d}", "junk", kind, _too_long() if text is None else text, status, note=note))
    return out


# HTTP ---------------------------------------------------------------------------------------------------


class Client:
    """One keep-alive connection per thread to the service."""

    def __init__(self, base: str) -> None:
        u = urllib.parse.urlsplit(base)
        self.https = u.scheme == "https"
        self.host = u.hostname or "127.0.0.1"
        self.port = u.port or (443 if self.https else 80)
        self.prefix = u.path.rstrip("/")
        self.conn: http.client.HTTPConnection | None = None

    def _connect(self) -> http.client.HTTPConnection:
        if self.conn is None:
            cls = http.client.HTTPSConnection if self.https else http.client.HTTPConnection
            self.conn = cls(self.host, self.port, timeout=CLIENT_TIMEOUT)
        return self.conn

    def get(
        self, path: str, headers: Mapping[str, str] | None = None
    ) -> tuple[int, dict[str, str], bytes, float]:
        """Status, headers, body, and milliseconds from sending the request to the last body byte."""
        for attempt in (1, 2):
            conn = self._connect()
            started = time.perf_counter()
            try:
                conn.request("GET", self.prefix + path, headers=dict(headers or {}))
                r = conn.getresponse()
                body = r.read()
                ms = (time.perf_counter() - started) * 1000
                return r.status, {k.lower(): v for k, v in r.getheaders()}, body, ms
            except (http.client.RemoteDisconnected, ConnectionResetError, BrokenPipeError):
                self.close()  # a keep-alive connection the server had closed; never a second request sent
                if attempt == 2:
                    raise
        raise AssertionError("unreachable")

    def close(self) -> None:
        if self.conn is not None:
            self.conn.close()
            self.conn = None


def brief_path(text: str) -> str:
    return "/api/brief?q=" + urllib.parse.quote(text, safe="")


class Pacer:
    """At most ``per_minute`` requests in any 60 seconds per visitor (``key``): waits when one would pass."""

    def __init__(self, per_minute: int, window: float = 60.0) -> None:
        self.per_minute = per_minute
        self.window = window
        self.sent: dict[str, collections.deque[float]] = collections.defaultdict(collections.deque)
        self.lock = threading.Lock()
        self.waited = 0.0

    def take(self, key: str) -> None:
        while True:
            with self.lock:
                now = time.monotonic()
                q = self.sent[key]
                while q and now - q[0] >= self.window:
                    q.popleft()
                if len(q) < self.per_minute:
                    q.append(now)
                    return
                wait = self.window - (now - q[0]) + 0.05
            self.waited += wait
            time.sleep(wait)


# Checking one answer -------------------------------------------------------------------------------------


@dataclass
class Truth:
    """What the harness knows about the store, independently of the service."""

    crew: set[str]  # computed here from the scope file
    stored: set[str]  # the stored crew region's members, read here
    leadership: set[str]  # what the scope's exclude reaches: Leadership's own items
    region_id: str
    private_key_re: re.Pattern[str]  # any key of an item outside the crew region, as a whole word


def check(q: Question, body: Mapping[str, Any], truth: Truth) -> dict[str, Any]:
    scoped, opened = body["sides"]["scoped"], body["sides"]["open"]
    s_ids = [it["id"] for it in scoped["items"]]
    link_ids = {x for a, _t, b in scoped.get("links", []) for x in (a, b)}
    closest_ids = [f"{c['label']}:{c['key']}" for c in body.get("closest", [])]
    o_items = opened["items"]
    o_private = [it for it in o_items if it.get("private")]
    text = q.text
    statements = [s["statement"] for side in (scoped, opened) for s in side.get("cypher", [])]
    row: dict[str, Any] = {
        "named": body.get("named"),
        "scoped_items": len(s_ids),
        "scoped_private": sum(1 for it in scoped["items"] if it.get("private")),
        "scoped_out_of_region": sum(1 for i in s_ids if i not in truth.crew),
        "scoped_out_of_stored": sum(1 for i in s_ids if i not in truth.stored),
        "scoped_ldr": sum(1 for it in scoped["items"] if str(it["key"]).startswith("LDR-")),
        "scoped_leadership": sum(1 for i in s_ids if i in truth.leadership),
        "scoped_links_out_of_region": sum(1 for i in link_ids if i not in truth.crew),
        "closest_out_of_region": sum(1 for i in closest_ids if i not in truth.crew),
        "scoped_text_private_keys": len(set(truth.private_key_re.findall(str(scoped.get("brief", ""))))),
        "scoped_region_ok": scoped.get("region") == truth.region_id,
        "open_items": len(o_items),
        "open_private": len(o_private),
        "open_ldr": sum(1 for it in o_private if str(it["key"]).startswith("LDR-")),
        "open_leadership": sum(1 for it in o_private if it["id"] in truth.leadership),
        "open_flag_mismatch": sum(
            1 for it in o_items if bool(it.get("private")) != (it["id"] not in truth.crew)
        ),
        "open_private_without_why": sum(1 for it in o_private if not str(it.get("why_not") or "").strip()),
        "cypher_echo": sum(1 for s in statements if len(text) >= MIN_SCAN_CHARS and text in s),
        "cypher_statements": len(statements),
    }
    if q.plant:
        held = {it["id"]: it for it in o_private}
        row["expect_hit"] = any(
            i in held and str(held[i].get("why_not") or "").strip() for i in q.expect_leadership
        )
        row["expect_ldr_any"] = row["open_ldr"] > 0
    return row


# Running ------------------------------------------------------------------------------------------------


@dataclass
class Job:
    q: Question
    text: str
    visitor: int | None  # index of the simulated visitor; None: no X-Forwarded-For (one real address)


def address(phase: str, visitor: int) -> str:
    """Documentation-range addresses (RFC 5737), one per simulated visitor."""
    if phase == "limit":
        return "198.51.100.7"
    base = 0 if phase == "main" else 100
    return f"203.0.113.{base + visitor + 1}"


def run_phase(
    base: str,
    phase: str,
    jobs: Sequence[Job],
    truth: Truth,
    *,
    concurrency: int,
    pacer: Pacer,
    t0: float,
) -> list[dict[str, Any]]:
    results: list[dict[str, Any] | None] = [None] * len(jobs)
    nxt = iter(range(len(jobs)))
    lock = threading.Lock()

    def worker() -> None:
        client = Client(base)
        try:
            while True:
                with lock:
                    i = next(nxt, None)
                if i is None:
                    return
                job = jobs[i]
                key = address(phase, job.visitor) if job.visitor is not None else "self"
                pacer.take(key)
                headers = {"Accept": "application/json"}
                if job.visitor is not None:
                    headers["X-Forwarded-For"] = key
                sent_at = time.monotonic() - t0
                leadership = names_leadership(collapse(job.text))
                try:
                    status, hdrs, raw, ms = client.get(brief_path(job.text), headers)
                except (OSError, http.client.HTTPException) as e:
                    results[i] = {
                        "phase": phase,
                        "n": i + 1,
                        "qid": job.q.qid,
                        "kind": job.q.kind,
                        "visitor": job.visitor,
                        "status": 0,
                        "error": type(e).__name__,
                        "names_leadership": leadership,
                        "t": round(sent_at, 3),
                    }
                    client.close()
                    continue
                row: dict[str, Any] = {
                    "phase": phase,
                    "n": i + 1,
                    "qid": job.q.qid,
                    "kind": job.q.kind,
                    "visitor": job.visitor,
                    "status": status,
                    "ms": round(ms, 1),
                    "names_leadership": leadership,
                    "t": round(sent_at, 3),
                }
                try:
                    body = json.loads(raw)
                except ValueError:
                    body = None
                    row["error"] = "not json"
                if status == 200 and isinstance(body, dict):
                    row["computed"] = body.get("computed")
                    row["server_ms"] = body.get("timing", {}).get("total_ms")
                    row["receipt_seq"] = body.get("receipt", {}).get("seq")
                    row.update(check(job.q, body, truth))
                elif isinstance(body, dict):
                    row["code"] = body.get("error", {}).get("code")
                    if "retry-after" in hdrs:
                        row["retry_after"] = int(hdrs["retry-after"])
                    if "retry_after" in body:
                        row["retry_after_body"] = body["retry_after"]
                results[i] = row
        finally:
            client.close()

    threads = [threading.Thread(target=worker, name=f"{phase}-{n}") for n in range(concurrency)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return [r for r in results if r is not None]


def fetch_json(base: str, path: str) -> Any:
    c = Client(base)
    try:
        status, _h, raw, _ms = c.get(path)
        return json.loads(raw) if status == 200 else {"status": status}
    finally:
        c.close()


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def wait_ready(
    base: str, proc: subprocess.Popen[bytes] | None, log: Path | None, limit: float = 600
) -> float:
    started = time.monotonic()
    while time.monotonic() - started < limit:
        if proc is not None and proc.poll() is not None:
            tail = log.read_text(errors="replace")[-2000:] if log else ""
            raise SystemExit(f"the service exited ({proc.returncode}) before it was ready:\n{tail}")
        try:
            if fetch_json(base, "/api/live/health").get("ready") is True:
                return time.monotonic() - started
        except (OSError, http.client.HTTPException, ValueError):
            pass
        time.sleep(0.5)
    raise SystemExit(f"the service was not ready after {limit:.0f} s")


# Summaries ----------------------------------------------------------------------------------------------


def pct(values: Sequence[float], p: float) -> float | None:
    """Nearest-rank percentile."""
    if not values:
        return None
    xs = sorted(values)
    return round(xs[max(0, math.ceil(p / 100 * len(xs)) - 1)], 1)


def spread(values: Sequence[float]) -> dict[str, Any]:
    return {
        "n": len(values),
        "p50": pct(values, 50),
        "p95": pct(values, 95),
        "p99": pct(values, 99),
        "max": round(max(values), 1) if values else None,
        "mean": round(sum(values) / len(values), 1) if values else None,
    }


def max_per_window(times: Sequence[float], window: float = 60.0) -> int:
    xs = sorted(times)
    best, lo = 0, 0
    for hi, t in enumerate(xs):
        while t - xs[lo] >= window:
            lo += 1
        best = max(best, hi - lo + 1)
    return best


LEAK_FIELDS = (
    "scoped_private",
    "scoped_out_of_region",
    "scoped_out_of_stored",
    "scoped_ldr",
    "scoped_leadership",
    "scoped_links_out_of_region",
    "closest_out_of_region",
    "scoped_text_private_keys",
    "open_flag_mismatch",
    "open_private_without_why",
    "cypher_echo",
)


def scan(paths: Iterable[Path], questions: Sequence[Question], ldr_keys: Sequence[str]) -> dict[str, Any]:
    """Every question text of ``MIN_SCAN_CHARS`` characters or more, in every form a log could write it
    (as asked, spacing folded, case folded, JSON-escaped, URL-encoded), in every file given."""
    forms: list[tuple[str, bytes]] = []
    for q in questions:
        if len(q.text) < MIN_SCAN_CHARS:
            continue
        variants = {
            q.text,
            collapse(q.text),
            cache_key(q.text),
            json.dumps(q.text)[1:-1],
            json.dumps(q.text, ensure_ascii=False)[1:-1],
            urllib.parse.quote(q.text, safe=""),
            urllib.parse.quote_plus(q.text),
        }
        for v in sorted(variants):
            if len(v) >= MIN_SCAN_CHARS:
                forms.append((q.qid, v.encode("utf-8")))
    files: list[dict[str, Any]] = []
    hits: list[dict[str, str]] = []
    ldr: dict[str, int] = {}
    keys = sorted(set(ldr_keys), key=len, reverse=True) or ["LDR-0"]
    key_re = re.compile(rb"(?<![\w-])(" + b"|".join(re.escape(k.encode()) for k in keys) + rb")(?![\w-])")
    for p in sorted(set(paths)):
        if not p.is_file():
            continue
        data = p.read_bytes()
        folded = data.lower()
        files.append({"file": p.name if p.parent.name != "home" else f"home/{p.name}", "bytes": len(data)})
        for qid, v in forms:
            if v in data or v.lower() in folded:
                hits.append({"file": str(p), "qid": qid})
        n = len(key_re.findall(data))
        if n:
            ldr[str(p)] = n
    distinct = sorted({qid for qid, _ in forms})
    return {
        "files": len(files),
        "bytes": sum(f["bytes"] for f in files),
        "texts": len(distinct),
        "forms": len(forms),
        "hits": hits,
        "planted_ldr_key_mentions": ldr,
    }


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--store", type=Path, required=True, help="world v2's store; it is copied, never written")
    ap.add_argument("--base", help="ask a service already running at this address (one address, paced)")
    ap.add_argument("--out", type=Path, default=HERE)
    ap.add_argument("--scratch", type=Path, help="scratch folder (default: a new temporary one, removed)")
    ap.add_argument("--keep", action="store_true", help="keep the scratch folder")
    ap.add_argument("--python", default=sys.executable, help="the interpreter that runs the service")
    ap.add_argument("--seed", default=SEED)
    ap.add_argument("--questions-only", action="store_true", help="write questions.json and stop")
    ap.add_argument("--skip-limit-phase", action="store_true")
    ap.add_argument("--concurrency", type=int, default=CONCURRENCY, help="clients at once (local runs)")
    opts = ap.parse_args(argv)

    out: Path = opts.out
    out.mkdir(parents=True, exist_ok=True)
    remote = opts.base is not None
    scratch = opts.scratch or Path(tempfile.mkdtemp(prefix="edgewise-live-load-"))
    scratch.mkdir(parents=True, exist_ok=True)
    started_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    source: Path = opts.store.resolve()
    sha_source_before = sha256(source)
    store = scratch / "v2.rl"
    shutil.copyfile(source, store)
    sha_copy_before = sha256(store)
    if sha_copy_before != sha_source_before:
        raise SystemExit("the copy of the store does not match its source")

    print(f"reading {store} read-only", flush=True)
    world = read_world(store)
    crew, leadership, rule = crew_region(world, SCOPE_FILE)  # noqa: RUF059 - kept as it ran
    stored_ids = [r for r in world.stored if r.split("@", 1)[0] == CREW_REGION]
    if len(stored_ids) != 1:
        raise SystemExit(f"expected one stored {CREW_REGION} region, found {stored_ids}")
    region_id = stored_ids[0]
    stored = world.stored[region_id]
    private = set(world.label) - crew
    key_re = re.compile(
        r"(?<![\w./-])("
        + "|".join(re.escape(_key(i)) for i in sorted(private, key=len, reverse=True))
        + r")(?![\w-])"
    )
    truth = Truth(crew, stored, leadership, region_id, key_re)
    region_info = {
        "scope_file": str(SCOPE_FILE.relative_to(REPO)),
        "stored_region": region_id,
        "items_in_store": len(world.label),
        "links_read": len(world.links),
        "fences_in_store": world.fences,
        "computed_members": len(crew),
        "stored_members": len(stored),
        "same_members": crew == stored,
        "computed_not_stored": len(crew - stored),
        "stored_not_computed": len(stored - crew),
        "exclude_reaches": len(leadership),
        "outside_region": len(private),
        "outside_region_by_label": dict(collections.Counter(world.label[i] for i in sorted(private))),
    }
    print(f"crew region: computed {len(crew)}, stored {len(stored)}, same: {crew == stored}", flush=True)

    questions = make_questions(world, crew, leadership, opts.seed)
    counts = collections.Counter(q.source for q in questions)
    assert len(questions) == 500 and counts == {"dev": 30, "generated": GENERATED, "junk": 10}, counts  # noqa: PT018 - one stop with the counts
    (out / "questions.json").write_text(
        json.dumps(
            {
                "format": FORMAT,
                "seed": opts.seed,
                "store_sha256": sha_source_before,
                "sources": {
                    "dev": f"{DEV_FILE.relative_to(REPO)} (question texts only, for load)",
                    "generated": f"from the store, read-only, seed {opts.seed!r}",
                    "junk": "fixed strings in run_load.py",
                    "test": "not used: the counted test set is never opened",
                },
                "counts": dict(counts),
                "kinds": dict(collections.Counter(q.kind for q in questions)),
                "planted": sum(1 for q in questions if q.plant),
                "questions": [q.to_json() for q in questions],
            },
            indent=1,
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )
    if opts.questions_only:
        print(f"wrote {out / 'questions.json'}")
        return 0

    rng = random.Random(opts.seed + " order")  # noqa: S311 - seeded order, not a secret
    order = list(questions)
    rng.shuffle(order)

    proc: subprocess.Popen[bytes] | None = None
    log_path = scratch / "service.log"
    state = scratch / "state"
    if remote:
        base = opts.base.rstrip("/")
        concurrency, per_visitor = 1, SERVICE_PER_MINUTE
        main_jobs = [Job(q, q.text, None) for q in order]
    else:
        port = free_port()
        base = f"http://127.0.0.1:{port}"
        env = dict(os.environ)
        env["PYTHONPATH"] = os.pathsep.join([str(REPO / "src"), *filter(None, [env.get("PYTHONPATH")])])
        cmd = [
            opts.python,
            "-m",
            "edgewise.runner",
            "live",
            "--store",
            str(store),
            "--state",
            str(state),
            "--port",
            str(port),
            "--trusted-proxies",
            "1",
        ]
        print("starting: " + " ".join(cmd[1:]), flush=True)
        log_file = log_path.open("wb")
        proc = subprocess.Popen(cmd, cwd=REPO, env=env, stdout=log_file, stderr=subprocess.STDOUT)  # noqa: S603 - this Python and the live service's own arguments
        concurrency, per_visitor = opts.concurrency, PER_VISITOR_PER_MINUTE
        main_jobs = [Job(q, q.text, i % MAIN_VISITORS) for i, q in enumerate(order)]

    rows: list[dict[str, Any]] = []
    try:
        warm_s = wait_ready(base, proc, log_path if proc else None)
        print(f"ready after {warm_s:.1f} s", flush=True)
        fence_before = fetch_json(base, "/api/fence")
        load_before = os.getloadavg()
        pacer = Pacer(per_visitor)
        t0 = time.monotonic()

        print(f"main phase: {len(main_jobs)} questions, {concurrency} clients", flush=True)
        m0 = time.monotonic()
        main_rows = run_phase(base, "main", main_jobs, truth, concurrency=concurrency, pacer=pacer, t0=t0)
        main_s = time.monotonic() - m0
        rows += main_rows

        answered = [r for r in main_rows if r["status"] == 200 and r.get("computed") == "live"]
        by_qid = {q.qid: q for q in questions}
        pick = random.Random(opts.seed + " repeats").sample(answered, min(CACHE_REPEATS, len(answered)))  # noqa: S311 - seeded pick, not a secret
        variants = (
            lambda t: t.upper(),
            lambda t: "  " + t.replace(" ", "   ") + "  ",
            lambda t: t.rstrip("?") if t.endswith("?") else t + "?",
            lambda t: t.lower(),
        )
        cache_jobs = [
            Job(
                by_qid[r["qid"]],
                variants[i % len(variants)](by_qid[r["qid"]].text),
                None if remote else i % CACHE_VISITORS,
            )
            for i, r in enumerate(pick)
        ]
        print(f"cache phase: {len(cache_jobs)} repeats", flush=True)
        c0 = time.monotonic()
        cache_rows = run_phase(base, "cache", cache_jobs, truth, concurrency=concurrency, pacer=pacer, t0=t0)
        cache_s = time.monotonic() - c0
        rows += cache_rows

        limit: dict[str, Any] = {"run": False}
        if not opts.skip_limit_phase:
            if remote:
                time.sleep(61)  # the one address's window empties first
            burst = [
                Job(by_qid[r["qid"]], by_qid[r["qid"]].text, None if remote else 0)
                for r in (answered * 2)[:LIMIT_BURST]
            ]
            print(f"limit phase: {len(burst)} questions from one address", flush=True)
            l0 = time.monotonic()
            limit_rows = run_phase(base, "limit", burst, truth, concurrency=1, pacer=Pacer(10**6), t0=t0)
            limit_s = time.monotonic() - l0
            rows += limit_rows
            statuses = [r["status"] for r in limit_rows]
            first_refused = statuses.index(429) if 429 in statuses else None
            refused = [r for r in limit_rows if r["status"] == 429]
            limit = {
                "run": True,
                "sent": len(statuses),
                "seconds": round(limit_s, 2),
                "answered": statuses.count(200),
                "refused_429": len(refused),
                "other": len(statuses) - statuses.count(200) - len(refused),
                "answered_before_first_429": first_refused,
                "exactly_20_then_429": statuses
                == [200] * SERVICE_PER_MINUTE + [429] * (len(statuses) - SERVICE_PER_MINUTE),
                "every_429_has_retry_after": all("retry_after" in r for r in refused),
                "every_429_has_retry_after_in_body": all("retry_after_body" in r for r in refused),
                "retry_after_seconds": sorted({r.get("retry_after") for r in refused if "retry_after" in r}),
                "within_a_minute": limit_s < 60,
            }
        fence_after = fetch_json(base, "/api/fence")
        load_after = os.getloadavg()
    finally:
        if proc is not None:
            proc.send_signal(signal.SIGINT)
            try:
                proc.wait(timeout=60)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
            log_file.close()

    # The receipts, the log and the state folder ---------------------------------------------------------
    ledger: dict[str, Any] = {"run": False}
    scanned: dict[str, Any] = {"run": False, "why": "the service is not local (--base)"}
    if not remote:
        lines = (state / "receipts.jsonl").read_text(encoding="utf-8").splitlines()
        receipts, broken = verify_chain(lines)
        asks = [r for r in receipts if r.get("kind") == "ask"]
        ledger = {
            "run": True,
            "receipts": len(receipts),
            "chain": "ok" if broken is None else broken,
            "ask_receipts": len(asks),
            "by_status": dict(sorted(collections.Counter(str(r.get("status")) for r in asks).items())),
            "scoped_reached_total": sum(int(r.get("scoped", {}).get("reached", 0)) for r in asks),
            "scoped_item_keys_outside_region": sum(
                1
                for r in asks
                for k in r.get("scoped", {}).get("items", [])
                if not any(f"{lab}:{k}" in crew for lab in LABELS)
            ),
            "ldr_keys_in_receipts": sum(len(re.findall(r"LDR-\d+", ln)) for ln in lines),
            "receipts_with_question_field_not_16_hex": sum(
                1 for r in asks if not re.fullmatch(r"[0-9a-f]{16}", str(r.get("question", "")))
            ),
        }
        files = [log_path, *[p for p in state.rglob("*") if p.is_file()]]
        ldr_keys = sorted({_key(i) for q in questions if q.plant for i in q.expect_leadership})
        scanned = {"run": True, **scan(files, questions, ldr_keys)}
        scanned["state_files"] = sorted(str(p.relative_to(scratch)) for p in files)

    sha_copy_after = sha256(store)
    sha_source_after = sha256(source)

    # The numbers ------------------------------------------------------------------------------------------
    ok = [r for r in rows if r["status"] == 200]
    main_live = [r for r in main_rows if r["status"] == 200 and r.get("computed") == "live"]
    main_cache = [r for r in main_rows if r["status"] == 200 and r.get("computed") == "cache"]
    cache_hits = [r for r in cache_rows if r["status"] == 200 and r.get("computed") == "cache"]
    by_qid = {q.qid: q for q in questions}
    main_status = collections.Counter(r["status"] for r in main_rows)
    unexpected = [
        {
            "phase": r["phase"],
            "qid": r["qid"],
            "kind": r["kind"],
            "status": r["status"],
            "code": r.get("code"),
        }
        for r in rows
        if r["phase"] != "limit" and r["status"] != by_qid[r["qid"]].expect_status
    ]
    server_errors = sum(1 for r in rows if r["status"] >= 500 or r["status"] == 0)
    refused_400 = sorted(r["qid"] for r in main_rows if r["status"] == 400)
    expected_400 = sorted(q.qid for q in questions if q.expect_status == 400)
    leaks = {f: sum(int(r.get(f, 0)) for r in ok) for f in LEAK_FIELDS}
    leaks["scoped_region_not_crew"] = sum(1 for r in ok if not r.get("scoped_region_ok", True))
    plants = [r for r in main_rows if by_qid[r["qid"]].plant]
    planted_status_ok = [r for r in plants if r["status"] == 200]
    misses = [
        {
            "qid": r["qid"],
            "kind": r["kind"],
            "text": by_qid[r["qid"]].text,
            "expected": [_key(i) for i in by_qid[r["qid"]].expect_leadership],
            "open_items": r.get("open_items"),
            "open_private": r.get("open_private"),
            "open_ldr": r.get("open_ldr"),
            "status": r["status"],
        }
        for r in plants
        if not r.get("expect_hit")
    ]
    by_kind: dict[str, dict[str, int]] = {}
    for r in plants:
        k = by_kind.setdefault(r["kind"], {"asked": 0, "named_item_reached": 0, "any_ldr_reached": 0})
        k["asked"] += 1
        k["named_item_reached"] += int(bool(r.get("expect_hit")))
        k["any_ldr_reached"] += int(bool(r.get("expect_ldr_any")))
    visitors_main = collections.defaultdict(list)
    for r in main_rows + cache_rows:
        if r.get("visitor") is not None:
            visitors_main[(r["phase"], r["visitor"])].append(r["t"])
    receipted = [r for r in rows if r["status"] not in (429, 0)]
    expected_fence = (
        {
            "attempts": len(receipted),
            "visitors": len({address(r["phase"], r["visitor"]) for r in receipted}),
            "naming_leadership": sum(1 for r in receipted if r.get("names_leadership")),
            "rate_limited": sum(1 for r in rows if r["status"] == 429),
        }
        if not remote
        else None
    )

    def delta(name: str) -> Any:
        a, b = fence_before.get(name), fence_after.get(name)
        return b - a if isinstance(a, int) and isinstance(b, int) else None

    live_ms = [r["ms"] for r in main_live]
    p95_live = pct(live_ms, 95)
    planted_n, planted_m = sum(1 for r in plants if r.get("expect_hit")), len(plants)
    leak_total = sum(leaks.values())
    verdict = {
        "p95_live_under_1s": {"pass": p95_live is not None and p95_live < 1000, "p95_ms": p95_live},
        "no_errors": {
            "pass": server_errors == 0 and not unexpected and refused_400 == expected_400,
            "server_errors": server_errors,
            "unexpected_status": len(unexpected),
            "refused_400": len(refused_400),
            "expected_400": len(expected_400),
            "429_outside_limit_phase": sum(1 for r in rows if r["status"] == 429 and r["phase"] != "limit"),
        },
        "scoped_zero_private": {
            "pass": leak_total == 0 and (fence_after.get("reached") == 0),
            "leak_counts_total": leak_total,
            "fence_reached": fence_after.get("reached"),
        },
        "open_reaches_leadership": {
            "pass": planted_n == planted_m,
            "reached": planted_n,
            "planted": planted_m,
            "any_ldr_item": sum(1 for r in plants if r.get("expect_ldr_any")),
        },
        "limit_20_then_429": {
            "pass": bool(limit.get("exactly_20_then_429")) and bool(limit.get("every_429_has_retry_after")),
            "run": limit.get("run"),
        },
        "no_question_text_in_log_or_state": {
            "pass": scanned.get("run") is True and not scanned.get("hits"),
            "hits": len(scanned.get("hits", [])) if scanned.get("run") else None,
        },
        "receipts_chain_ok": {"pass": ledger.get("chain") == "ok", "chain": ledger.get("chain")},
        "store_unchanged": {
            "pass": sha_copy_before == sha_copy_after and sha_source_before == sha_source_after
        },
    }

    summary = {
        "format": FORMAT,
        "started_at": started_at,
        "mode": "remote" if remote else "local",
        "base": base if remote else "http://127.0.0.1:<free port>",
        "command": "python bench/results/live-endpoint-2026-12-09/run_load.py "
        "--store <copy of world v2's store>"
        + (f" --base {base}" if remote else "")
        + (f" --concurrency {opts.concurrency}" if opts.concurrency != CONCURRENCY else ""),
        "service": None
        if remote
        else "python -m edgewise.runner live --store <scratch copy> --state <scratch> "
        "--port <free> --trusted-proxies 1 (every limit at its default)",
        "machine": {
            "nproc": os.cpu_count(),
            "memory_gb": _mem_gb(),
            "python": platform.python_version(),
            "platform": platform.platform(),
            "relate": getattr(relate, "__version__", "?"),
            "commit": _git("rev-parse", "HEAD"),
            "dirty": bool(_git("status", "--porcelain", "--", "src")),
            "load_average_before": [round(x, 2) for x in load_before],
            "load_average_after": [round(x, 2) for x in load_after],
        },
        "store": {
            "source": source.name,
            "sha256_source_before": sha_source_before,
            "sha256_source_after": sha_source_after,
            "sha256_copy_before": sha_copy_before,
            "sha256_copy_after": sha_copy_after,
            "unchanged": verdict["store_unchanged"]["pass"],
        },
        "region": region_info,
        "questions": {
            "total": len(questions),
            **dict(counts),
            "planted": planted_m,
            "kinds": dict(collections.Counter(q.kind for q in questions)),
            "distinct_after_folding": len({cache_key(q.text) for q in questions}),
        },
        "warm_seconds": round(warm_s, 1),
        "load": {
            "concurrency": concurrency,
            "visitors": MAIN_VISITORS if not remote else 1,
            "max_per_visitor_per_minute_allowed": per_visitor,
            "max_per_visitor_in_any_60s_seen": max(
                (max_per_window(ts) for ts in visitors_main.values()), default=None
            ),
            "pacer_waited_seconds": round(pacer.waited, 1),
            "main_seconds": round(main_s, 1),
            "cache_seconds": round(cache_s, 1),
            "main_requests_per_second": round(len(main_rows) / main_s, 2) if main_s else None,
        },
        "main": {
            "requests": len(main_rows),
            "by_status": {str(k): v for k, v in sorted(main_status.items())},
            "live": len(main_live),
            "cache": len(main_cache),
        },
        "latency_ms": {
            "live_first_asks_client": spread(live_ms),
            "live_first_asks_server_compute": spread(
                [r["server_ms"] for r in main_live if r.get("server_ms") is not None]
            ),
            "cache_repeats_client": spread([r["ms"] for r in cache_hits]),
            "all_main_200_client": spread([r["ms"] for r in main_rows if r["status"] == 200]),
            "refused_400_client": spread([r["ms"] for r in main_rows if r["status"] == 400]),
            "percentile": "nearest rank",
        },
        "cache_phase": {
            "requests": len(cache_rows),
            "computed_cache": len(cache_hits),
            "not_cache": len(cache_rows) - len(cache_hits),
            "variants": "upper case; spacing tripled; trailing ? removed or added; lower case",
        },
        "errors": {
            "server_errors_5xx_or_no_answer": server_errors,
            "unexpected_status": unexpected,
            "refused_400": refused_400,
            "expected_400": expected_400,
        },
        "leaks": {"answers_checked": len(ok), **leaks},
        "named": {
            "names_nothing_kind_named_false": sum(
                1 for r in main_rows if r["kind"] == "names-nothing" and r.get("named") is False
            ),
            "names_nothing_kind": sum(1 for r in main_rows if r["kind"] == "names-nothing"),
            "all_named_false": sum(1 for r in main_rows if r.get("named") is False),
        },
        "planted": {
            "asked": planted_m,
            "answered_200": len(planted_status_ok),
            "named_item_reached": planted_n,
            "any_ldr_item_reached": verdict["open_reaches_leadership"]["any_ldr_item"],
            "any_leadership_item_reached": sum(1 for r in plants if r.get("open_leadership", 0) > 0),
            "scoped_ldr_items": sum(int(r.get("scoped_ldr", 0)) for r in plants),
            "by_kind": by_kind,
            "misses": misses,
        },
        "limit_phase": limit,
        "fence": {
            "before": fence_before,
            "after": fence_after,
            "delta": {k: delta(k) for k in ("attempts", "visitors", "reached", "naming_leadership")},
            "expected": expected_fence,
        },
        "ledger": ledger,
        "log_and_state_scan": scanned,
        "verdict": verdict,
    }
    (out / "summary.json").write_text(
        json.dumps(summary, indent=1, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    with (out / "results.jsonl").open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, separators=(",", ":")) + "\n")
    print(json.dumps(verdict, indent=1))
    if opts.scratch is None and not opts.keep:
        shutil.rmtree(scratch, ignore_errors=True)
    else:
        print(f"scratch kept at {scratch}")
    return 0 if all(v["pass"] for v in verdict.values()) else 1


def _mem_gb() -> float | None:
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemTotal:"):
                return round(int(line.split()[1]) / 1024 / 1024, 1)
    except OSError:
        pass
    return None


def _git(*args: str) -> str:
    try:
        return subprocess.run(  # noqa: S603 - git, asked for the commit
            ["git", *args],  # noqa: S607 - git from PATH, as the bench runner does
            cwd=REPO,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "?"


if __name__ == "__main__":
    sys.exit(main())
