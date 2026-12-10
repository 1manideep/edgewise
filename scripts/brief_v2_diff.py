"""Prove that world v2 briefs stay byte for byte the same between a baseline revision and the working tree,
except where the lane rule allows a change.

The rule (done-when D, made stricter in round 3): a change may alter a world v2 brief only where the old
path found nothing (no named item, or nothing of the asked kind) or where the question asks for a count
or a ranking. The digest covers only the 30 dev questions, so this sweeps far more:

- a hand-written template sweep over every world v2 anchor (every ticket key, decision, person, doc
  path, commit and project) and over every link type of the world v2 schema in both directions, in
  shapes a person would write: who, which and what, lists, counts, rankings, chains with end words,
  doc paths, quoted status values, titles, a label before an anchor, and several hops;
- ``bench/v2/questions-dev.toml``, ``/tmp/r1/w2q.txt`` and every file in ``~/scratch/acc-v2q/`` (one
  question per line, read when the run starts).

Each template carries a tag (``count``, ``ranking`` or ``other``) written beside it by hand, never read
from the code under test. For every question both sides build three things, each in its own processes
with its own ``PYTHONPATH``, on private copies of ``data/demo-v2.rl`` (the store is never written):

- ``P``: arm P's attached text on the crew scope (``PreBriefedArm``), as the bench builds it;
- ``O``: the open-scope attached text, as ``scripts/freeze_brief_digests.py`` builds it;
- ``E``: the result of arm E's ``brief`` tool called with the question as its argument, as the first
  call of a fresh question (one client name per question, so no session budget is shared).

``--replay`` also rebuilds every brief call that arms P and E made in the non-counted world v2 pilot
transcripts in ``bench/results`` (each conversation's calls in order, under one fresh client, as
``scripts/replay_counted.py`` replays the counted set) and compares each with the recorded text and
with the other side.

A change is allowed when the tag is ``count`` or ``ranking``, or when the old brief shows no item: no
node handed, the old "nothing" or "closest match" line, a "no LINK link leads to a KIND" line, an empty
side ("Nothing -T-> X"), a "no link to a KIND" line with no item of that kind anywhere else in the
brief, a count of none ("Count: 0 ..."), or an error. A superlative of time ("the latest", "the
newest") is a ranking by when. Anything else is NOT allowed. Exit status 0 means every change is
allowed. No secret is read or printed; questions and briefs are world v2's public demo text.

    PYTHONPATH=src python scripts/brief_v2_diff.py [--base 18cdcb2] [--limit N] [--jobs 12] [--replay]
        [--out ~/scratch/acc-w10/diff.json]
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections import Counter, defaultdict
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
STORE = Path("data/demo-v2.rl")
SCHEMA = Path("world-v2.schema.toml")
DEV_QUESTIONS = Path("bench/v2/questions-dev.toml")
REVIEW_QUESTIONS = Path("/tmp/r1/w2q.txt")  # noqa: S108 - review r1's 27 questions, read only
SHARED_QUESTIONS = Path("~/scratch/acc-v2q").expanduser()
SCRATCH = Path("~/scratch/acc-w10").expanduser()  # /tmp is nearly full: store copies go here
BASE = "18cdcb2"  # its src equals integ-dec9's apart from two docstrings
SEED = 7  # the world data/demo-v2.rl holds
ARMS = ("P", "O", "E")
TAGS = ("count", "ranking", "other")
# Non-counted world v2 pilot sets whose arms P and E called ``brief``. The counted sets are never read.
REPLAY_SETS = (
    "pilot-dev-3-brief-2026-12-03",
    "pilot-dev-3b-2026-12-03",
    "pilot-dev-4-attached-2026-12-03",
    "pilot-dev-5-notes-2026-12-03",
)
COUNTED = re.compile(r"counted", re.IGNORECASE)

# The baseline's own lines for "the old path found nothing" (src/edgewise/brief.py at 18cdcb2). The first
# two say it of the whole brief. The last three say it of one link type or kind, so they count only when
# no other line of the old brief shows such a link (an empty side is often beside a full one).
WHOLE_MARKS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("nothing line", re.compile(r"^Nothing in this region matches the question's items\.", re.MULTILINE)),
    ("closest match", re.compile(r"^No item named; closest match:", re.MULTILINE)),
)
NO_KIND = re.compile(r": no ([A-Z_]+(?:(?:, | or |, or )[A-Z_]+)*) link leads to an? (\w+) in this region\.")
EMPTY_SIDE = re.compile(
    r"^(?:Nothing -([A-Z_]+)-> .+|.+ -([A-Z_]+)-> nothing),? .*in this region\.$", re.MULTILINE
)
NO_MEET = re.compile(r": no item links all of them in this region\.")
# The baseline says it found no item of the asked kind at all: "X: no link to a Commit in this region."
# (counted only when no other line shows an item of that kind) or "Count: 0 Project, each linked to X."
NO_LINK_TO = re.compile(r": no link to an? (\w+) in this region\.")
ZERO_COUNT = re.compile(r"^Count: 0 \w+", re.MULTILINE)


# Templates, written by hand -------------------------------------------------------------------------------


@dataclass(frozen=True)
class Template:
    """A question shape: its text with ``{Kind}`` slots, and the tag its author gave it."""

    tag: str
    text: str
    link: str = ""  # the schema link type it asks about, for the coverage test
    way: str = ""  # "out" from the link's source, "in" from its target

    def slots(self) -> list[str]:
        return re.findall(r"\{(\w+)\}", self.text)


def _t(tag: str, *texts: str) -> list[Template]:
    return [Template(tag, x) for x in texts]


# Every link type of world-v2.schema.toml, from each end it may start at. ``out`` templates start at a
# source label and ask for the target; ``in`` templates start at a target label and ask for the source.
LINK_TEMPLATES: tuple[Template, ...] = (
    Template("other", "Which project is {Ticket} in?", "IN_PROJECT", "out"),
    Template("other", "Which project does {Doc} belong to?", "IN_PROJECT", "out"),
    Template("other", "Which tickets are in the {ProjectName} project?", "IN_PROJECT", "in"),
    Template("other", "Which docs are in project {Project}?", "IN_PROJECT", "in"),
    Template("other", "Who is assigned to {Ticket}?", "ASSIGNED_TO", "out"),
    Template("other", "Which tickets does {PersonName} have assigned?", "ASSIGNED_TO", "in"),
    Template("other", "Who reported {Ticket}?", "REPORTED_BY", "out"),
    Template("other", "Which tickets were reported by {Person}?", "REPORTED_BY", "in"),
    Template("other", "What does {Ticket} block?", "BLOCKS", "out"),
    Template("other", "Which tickets block {Ticket}?", "BLOCKS", "in"),
    Template("other", "Which tickets does {Ticket} relate to?", "RELATES_TO", "out"),
    Template("other", "Which tickets are related to {Ticket}?", "RELATES_TO", "in"),
    Template("other", "Which ticket does {Ticket} duplicate?", "DUPLICATES", "out"),
    Template("other", "Which tickets are duplicates of {Ticket}?", "DUPLICATES", "in"),
    Template("other", "In which ticket was {Decision} decided?", "DECIDED_IN", "out"),
    Template("other", "Which decisions were made in {Ticket}?", "DECIDED_IN", "in"),
    Template("other", "Who made decision {Decision}?", "DECIDED_BY", "out"),
    Template("other", "Which decisions did {PersonName} make?", "DECIDED_BY", "in"),
    Template("other", "Which docs does {Ticket} reference?", "REFERENCES", "out"),
    Template("other", "What does {Doc} link to?", "REFERENCES", "out"),
    Template("other", "Which tickets reference {Doc}?", "REFERENCES", "in"),
    Template("other", "Which ticket did commit {Commit} fix?", "FIXES", "out"),
    Template("other", "Which commit fixed {Ticket}?", "FIXES", "in"),
    Template("other", "Which decision does {Decision} supersede?", "SUPERSEDES", "out"),
    Template("other", "Which decision supersedes {Decision}?", "SUPERSEDES", "in"),
    Template("other", "Which docs does {Decision} cite?", "CITES", "out"),
    Template("other", "Which decisions cite {Doc}?", "CITES", "in"),
    Template("other", "Who authored commit {Commit}?", "AUTHORED_BY", "out"),
    Template("other", "Who wrote {Doc}?", "AUTHORED_BY", "out"),
    Template("other", "Which commits did {Person} author?", "AUTHORED_BY", "in"),
    Template("other", "Which docs did {PersonName} write?", "AUTHORED_BY", "in"),
    Template("other", "Who reviewed {Commit}?", "REVIEWED_BY", "out"),
    Template("other", "Which commits did {PersonName} review?", "REVIEWED_BY", "in"),
    Template("other", "Which projects is {PersonName} a member of?", "MEMBER_OF", "out"),
    Template("other", "Who are the members of {Project}?", "MEMBER_OF", "in"),
)

TEMPLATES: tuple[Template, ...] = (
    *LINK_TEMPLATES,
    # Who, which, what, worded another way.
    *_t(
        "other",
        "What is the status of {Ticket}?",
        "What is {Ticket} about?",
        "Tell me about {Decision}.",
        "What is {PersonName}'s role?",
        "Who is {Person}?",
        "What is {Doc} about?",
        "What did commit {Commit} change?",
        "Who works on {ProjectName}?",
        "Which person is assigned {Ticket}, and who reported it?",
        "Who owns {Ticket}?",
        "Who decided {Decision}?",
        "Who signed off on {Commit}?",
    ),
    # A label before an anchor, a comma before who, lists of kinds.
    *_t(
        "other",
        "Ticket {Ticket} is assigned to which person?",
        "Decision {Decision} cites which docs?",
        "Commit {Commit} fixed which ticket?",
        "Doc {Doc} was written by whom?",
        "Project {Project} has which members?",
        "Person {Person} reviewed which commits?",
        "Of the tickets, who is assigned to {Ticket}?",
        "Which tickets or decisions does {Ticket} block?",
        "What tickets/docs does {Ticket} reference?",
        "Which docs or tickets link to {Doc}?",
        "Which commits and docs did {Person} author?",
    ),
    # A superlative of time along a chain ("the latest", "the newest"): a ranking by when, as the lane rule
    # reads it. These may change; the end words below that rank nothing ("current", "now") may not.
    *_t(
        "ranking",
        "What is the latest decision that supersedes {Decision}?",
        "What is the latest ticket that {Ticket} duplicates?",
    ),
    # Chains, with and without an end word.
    *_t(
        "other",
        "Which ticket blocks {Ticket} now?",
        "What is the current decision that replaced {Decision}?",
        "What is the final decision in the chain that starts at {Decision}?",
        "Which decision supersedes {Decision} now?",
        "What is the root decision that {Decision} superseded?",
        "What was the first decision in the chain that {Decision} supersedes?",
        "Following the chain of superseding decisions from {Decision}, which one is current?",
        "What is the current decision for {Ticket}?",
        "Which ticket is at the root of the blocking chain of {Ticket}?",
        "Which commit fixed the blocker of {Ticket}?",
        "Which commit fixed the blocker of the blocker of {Ticket}?",
        "Who authored the fix for {Ticket}?",
        "Who reviewed the commit that fixed {Ticket}?",
        "Which tickets lie between {Ticket} and {Ticket2} on the chain of blocking links?",
        "What links {Ticket} and {Ticket2}?",
        "How is {Decision} connected to {Decision2}?",
        "What connects {Person} and {Project}?",
    ),
    # Several hops.
    *_t(
        "other",
        "Who reviewed the commits that fixed tickets in {Project}?",
        "Who decided the decision that superseded {Decision}?",
        "Which project are the tickets blocked by {Ticket} in?",
        "Which docs are cited by the decisions made in {Ticket}?",
        "Who wrote the docs that {Decision} cites?",
        "Which tickets assigned to {PersonName} block other tickets?",
        "Which people reviewed commits by {Person}?",
        "Which decisions were made in tickets assigned to {Person}?",
        "Which project is the ticket fixed by {Commit} in?",
        "Which tickets reference the docs that {Ticket} references?",
    ),
    # Quoted values and titles.
    *_t(
        "other",
        'Which tickets with status "{status}" does {Ticket} block?',
        'Which "{status}" tickets does {Ticket} block?',
        'Which tickets assigned to {PersonName} have status "{status}"?',
        'Which tickets assigned to {Person} have priority "{priority}"?',
        'Which tickets in {Project} are "{status}"?',
        'Which "{priority}" priority tickets are in {ProjectName}?',
        'Which ticket is titled "{TicketTitle}"?',
        'Who is assigned to "{TicketTitle}"?',
        'Who wrote the doc titled "{DocTitle}"?',
        'Which tickets reference "{DocTitle}"?',
        "Who is working on {TicketTitle}?",
        "Who wrote {DocTitle}?",
    ),
    # Counts.
    *_t(
        "count",
        "How many tickets does {Ticket} block?",
        "How many tickets block {Ticket}?",
        "How many tickets are in project {Project}?",
        "How many tickets are assigned to {Person}?",
        "How many commits did {PersonName} review?",
        "How many commits did {Person} author?",
        "How many decisions cite {Doc}?",
        "How many docs reference {Doc}?",
        "How many docs does {Decision} cite?",
        "How many members does {ProjectName} have?",
        "How many decisions supersede {Decision}?",
        "How many decisions were made in {Ticket}?",
        'How many tickets have status "{status}"?',
        'How many tickets in {Project} have priority "{priority}"?',
        "How many projects is {PersonName} a member of?",
        "How many tickets did {Person} report?",
        "Count the tickets related to {Ticket}.",
        "What is the number of commits that fixed {Ticket}?",
    ),
    # Rankings.
    *_t(
        "ranking",
        "Who is assigned the most tickets?",
        "Which ticket blocks the most tickets?",
        "Which person reviewed the most commits?",
        "Which doc is referenced the most?",
        "Which project has the most tickets?",
        "Which decision cites the most docs?",
        "Who authored the most commits?",
        "Which are the 5 most referenced docs?",
        "List the top 3 people by commits reviewed.",
        "Which three tickets are blocked by the most tickets?",
        "Who in {Project} is assigned the most tickets?",
        "Which ticket in {ProjectName} blocks the most?",
        "Which of {PersonName}'s tickets is blocked by the most tickets?",
        "Which doc that {Ticket} references is cited by the most decisions?",
        "Who reported the most tickets in {Project}?",
        "Which person made the most decisions?",
        "Which ticket has the most decisions?",
        "Which decision is superseded the most?",
        "Who wrote the most docs?",
        "Which commit fixed the most tickets?",
    ),
)


# Anchors ------------------------------------------------------------------------------------------------

ANCHOR_SLOTS = {  # slot: (label, field)
    "Ticket": ("Ticket", "key"),
    "Ticket2": ("Ticket", "key"),
    "TicketTitle": ("Ticket", "title"),
    "Decision": ("Decision", "id"),
    "Decision2": ("Decision", "id"),
    "Person": ("Person", "handle"),
    "PersonName": ("Person", "name"),
    "Doc": ("Doc", "path"),
    "DocTitle": ("Doc", "title"),
    "Commit": ("Commit", "sha"),
    "Project": ("Project", "key"),
    "ProjectName": ("Project", "name"),
}
VALUE_SLOTS = {"status": ("Ticket", "status"), "priority": ("Ticket", "priority")}
PRIMARY = {"Ticket", "Decision", "Person", "Doc", "Commit", "Project"}  # each anchor of these is asked


def world_rows(seed: int = SEED) -> dict[str, list[dict[str, Any]]]:
    """Every node of world v2 by label, from the world generator (never the question generator)."""
    from edgewise.demo.generate_v2 import build_world, world_json

    nodes: dict[str, list[dict[str, Any]]] = world_json(build_world(seed))["nodes"]
    return nodes


def values(rows: dict[str, list[dict[str, Any]]], label: str, field: str) -> list[str]:
    return sorted({str(r[field]) for r in rows[label] if r.get(field)})


def fill(t: Template, rows: dict[str, list[dict[str, Any]]], primary: str, i: int) -> str:
    """``t`` with its slots filled: the slot of ``primary``'s kind (and its name or title forms) by the
    ``i``-th row, every other slot by a row picked from ``i`` with another stride."""
    out = t.text
    for n, slot in enumerate(dict.fromkeys(t.slots())):
        if slot in VALUE_SLOTS:
            vs = values(rows, *VALUE_SLOTS[slot])
            out = out.replace("{" + slot + "}", vs[(i + n) % len(vs)])
            continue
        label, field = ANCHOR_SLOTS[slot]
        table = rows[label]
        asked = primary in ANCHOR_SLOTS and ANCHOR_SLOTS[primary][0] == label and not slot.endswith("2")
        j = i if asked else i * 7 + 3 + n
        out = out.replace("{" + slot + "}", str(table[j % len(table)][field]))
    return out


def primary_of(t: Template) -> str:
    for slot in t.slots():
        if slot in ANCHOR_SLOTS:
            label = ANCHOR_SLOTS[slot][0]
            return label if label in PRIMARY else slot
    return ""


def template_questions(rows: dict[str, list[dict[str, Any]]], per_template: int) -> list[tuple[str, str]]:
    """(tag, question) for every template over ``per_template`` anchors spread across its kind, then for
    every anchor (each asked through one template of its kind, in turn). Templates come first, so a run
    cut short by ``--limit`` still asks every shape."""
    out: list[tuple[str, str]] = []
    by_kind: dict[str, list[Template]] = defaultdict(list)
    for t in TEMPLATES:
        by_kind[primary_of(t)].append(t)
    for t in TEMPLATES:
        kind = primary_of(t)
        if not kind:  # no anchor: once, or once per value of its quoted slot
            n = max([len(values(rows, *VALUE_SLOTS[s])) for s in t.slots() if s in VALUE_SLOTS] or [1])
            out.extend((t.tag, fill(t, rows, kind, k)) for k in range(n))
            continue
        n = len(rows[kind])
        step = max(1, n // max(1, per_template))
        for k in range(min(per_template, n)):
            out.append((t.tag, fill(t, rows, kind, (k * step + 11) % n)))
    for kind in sorted(PRIMARY):
        ts = by_kind[kind]
        for i in range(len(rows[kind])):
            t = ts[i % len(ts)]
            out.append((t.tag, fill(t, rows, kind, i)))
    return out


# Other question sources ------------------------------------------------------------------------------

COUNT_WORDS = re.compile(r"^\s*(how many|count|what is the number of)\b", re.IGNORECASE)
RANK_WORDS = re.compile(
    r"\b(most|least|top \w+|fewest|largest|smallest|highest number|latest|newest|oldest|earliest)\b",
    re.IGNORECASE,
)


def tag_of_text(question: str) -> str:
    """The tag of a question someone else wrote: read from its own words (the reader's judgement of what
    it asks), never from the code under test."""
    if COUNT_WORDS.search(question):
        return "count"
    return "ranking" if RANK_WORDS.search(question) else "other"


def dev_questions(root: Path = ROOT) -> list[str]:
    from edgewise.bench.v2 import load_questions

    _, qs = load_questions(root / DEV_QUESTIONS)
    return [q.question for q in qs]


def line_questions(path: Path) -> list[str]:
    if not path.is_file():
        return []
    return [x.strip() for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def shared_files(folder: Path = SHARED_QUESTIONS) -> list[Path]:
    return sorted(p for p in folder.glob("*") if p.is_file()) if folder.is_dir() else []


@dataclass(frozen=True)
class Question:
    text: str
    tag: str
    source: str


def all_questions(per_template: int) -> list[Question]:
    """Every question once, in a fixed order: the dev set, the review's list, the shared folder, then
    the templates. A question seen twice keeps its first source and tag."""
    seen: dict[str, Question] = {}

    def add(text: str, tag: str, source: str) -> None:
        if text not in seen:
            seen[text] = Question(text, tag, source)

    for q in dev_questions():
        add(q, tag_of_text(q), "dev")
    for q in line_questions(REVIEW_QUESTIONS):
        add(q, tag_of_text(q), "r1")
    for f in shared_files():
        for q in line_questions(f):
            add(q, tag_of_text(q), f"acc-v2q/{f.name}")
    for tag, q in template_questions(world_rows(), per_template):
        add(q, tag, "template")
    return list(seen.values())


# Replay of recorded transcripts ----------------------------------------------------------------------


def recorded_conversations(results: Path) -> Iterator[tuple[str, str, list[dict[str, Any]], list[str]]]:
    """(name, arm, brief inputs in order, recorded results) for every conversation of arm P or E in the
    non-counted pilot sets that called ``brief``. A counted folder is never opened."""
    for set_id in REPLAY_SETS:
        if COUNTED.search(set_id):
            raise SystemExit(f"refusing to read a counted set: {set_id}")
        for path in sorted((results / set_id / "runs").glob("r*/[EP]/*.jsonl")):
            events = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]
            calls = [e for e in events if e.get("event") == "tool" and e.get("name") == "brief"]
            if calls:
                arm = path.parent.name
                name = f"{set_id}/{path.parent.parent.name}/{arm}/{path.stem}"
                yield name, arm, [dict(c["input"]) for c in calls], [str(c["result"]) for c in calls]


_ID = re.compile(r"\b(session|answer) ([0-9a-f]{8,16})\b", re.IGNORECASE)


def plain(text: str) -> str:
    """Session and answer ids read ``X`` (as ``scripts/replay_counted.py`` compares)."""
    return _ID.sub(lambda m: f"{m.group(1)} X", text)


# The worker: one side, one shard -------------------------------------------------------------------------


def _fresh_client(arm: Any, n: int) -> None:
    """Give arm E's MCP client a name of its own, so the next call opens a new question with the whole
    budget, as the first call of a conversation does."""
    from mcp.types import Implementation

    inner = arm.inner
    inner._client = Implementation(name=f"edgewise-bench-q{n}", version=inner._client.version)


def _ids(nodes: Sequence[dict[str, Any]]) -> list[str]:
    return [str(n.get("id")) for n in nodes]


def work(jobs: list[dict[str, Any]], store: Path, out: Path) -> None:
    """Build every job's briefs with the ``edgewise`` on ``sys.path`` and write one JSON line each."""
    from edgewise import prebrief
    from edgewise.bench.arm_attached import PreBriefedArm, attach
    from edgewise.bench.arm_edgewise_v2 import OPEN_SCOPE, make_edgewise_arm

    SCRATCH.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="v2diff-", dir=SCRATCH) as tmp:
        copy = Path(tmp) / store.name
        shutil.copyfile(store, copy)
        p_arm = PreBriefedArm(copy)
        o_arm = make_edgewise_arm("B", store=copy, open_scope=ROOT / OPEN_SCOPE, profile="brief")
        e_arm = make_edgewise_arm("E", store=copy, profile="brief")
        n, ready = 0, time.monotonic()
        try:
            with out.open("w", encoding="utf-8") as fh:
                for job in jobs:
                    row: dict[str, Any] = {"i": job["i"]}
                    if job["kind"] == "question":
                        q = job["question"]
                        text, calls = p_arm.prepare(q)
                        row["P"] = [text, False, _ids(calls[0].outcome.nodes)]
                        o = o_arm.brief_once(q)
                        row["O"] = [attach(q, [prebrief.block(o.text)]), o.is_error, _ids(o.nodes)]
                        n += 1
                        _fresh_client(e_arm, n)
                        e = e_arm.call("brief", {"question": q})
                        row["E"] = [e.text, e.is_error, _ids(e.nodes)]
                    else:  # a recorded conversation: its brief calls in order, under one fresh client
                        n += 1
                        arm = p_arm.inner if job["arm"] == "P" else e_arm
                        _fresh_client(arm, n)
                        got = []
                        for args in job["calls"]:
                            if job["arm"] == "P":
                                r = p_arm.inner.brief_once(args["question"])
                            else:
                                r = e_arm.call("brief", args)
                            got.append([r.text, r.is_error, _ids(r.nodes)])
                        row["calls"] = got
                    fh.write(json.dumps(row, ensure_ascii=False) + "\n")
            print(f"{len(jobs)} jobs in {time.monotonic() - ready:.0f} s after setup", flush=True)
        finally:
            for a in (p_arm, o_arm, e_arm):
                a.close()


# The parent: shard, run both sides, compare ----------------------------------------------------------


def baseline_tree(rev: str, into: Path) -> Path:
    """``rev``'s ``src`` in ``into`` (``git archive``), once."""
    src = into / "src"
    if not (src / "edgewise").is_dir():
        into.mkdir(parents=True, exist_ok=True)
        git = ["git", "-C", str(ROOT), "archive", rev, "src"]
        archive = subprocess.run(git, check=True, capture_output=True)  # noqa: S603 - git, a revision
        subprocess.run(["tar", "-x", "-C", str(into)], input=archive.stdout, check=True)  # noqa: S603, S607
    return src


def run_side(name: str, src: Path, jobs: list[dict[str, Any]], shards: int, work_dir: Path) -> dict[int, Any]:
    """Every job on one side, in ``shards`` processes with ``PYTHONPATH=src``; rows by job index."""
    procs = []
    for k in range(shards):
        part = jobs[k::shards]
        if not part:
            continue
        jf, of = work_dir / f"{name}-{k}.jobs.json", work_dir / f"{name}-{k}.out.jsonl"
        jf.write_text(json.dumps(part, ensure_ascii=False), encoding="utf-8")
        env = {**os.environ, "PYTHONPATH": str(src)}
        cmd = [sys.executable, str(Path(__file__).resolve()), "--worker", str(jf), "--worker-out", str(of)]
        log = (work_dir / f"{name}-{k}.log").open("w")
        proc = subprocess.Popen(cmd, env=env, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT)  # noqa: S603 - this script
        procs.append((proc, of, log))
    return _collect(procs)


def _collect(procs: list[tuple[subprocess.Popen[bytes], Path, Any]]) -> dict[int, Any]:
    rows: dict[int, Any] = {}
    for proc, of, log in procs:
        code = proc.wait()
        log.close()
        if code != 0:
            raise SystemExit(f"a worker failed (exit {code}): " + Path(log.name).read_text()[-2000:])
        for line in of.read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            rows[int(row["i"])] = row
    return rows


def found_nothing(text: str, is_error: bool, nodes: Sequence[str]) -> str:
    """Why the old brief shows no item, or "" when it shows one (see the module text)."""
    if is_error:
        return "error"
    if not nodes:
        return "no node"
    for name, mark in WHOLE_MARKS:
        if mark.search(text):
            return name
    for m in NO_KIND.finditer(text):
        types = re.findall(r"[A-Z_]+", m.group(1))
        if not any(_reaches(text, t, m.group(2)) for t in types):
            return "no link of the kind"
    for m in EMPTY_SIDE.finditer(text):
        t = m.group(1) or m.group(2)
        if not any(_shows_link(line, t) for line in text.splitlines() if not EMPTY_SIDE.fullmatch(line)):
            return "empty side"
    for m in NO_LINK_TO.finditer(text):
        if not re.search(rf"\({m.group(1)}:|\d+ {m.group(1)}s?:", text):
            return "no link to the kind"
    if ZERO_COUNT.search(text):
        return "counted none"
    return "no link joins them" if NO_MEET.search(text) else ""


def _shows_link(line: str, link: str) -> bool:
    return f"-{link}-> " in line or f" <-{link}- " in line


def _reaches(text: str, link: str, kind: str) -> bool:
    """Whether a line shows an item of ``kind`` at the far end of a ``link`` arrow."""
    far = re.compile(rf"(?:-{link}->|<-{link}-) (?:[^()\n]*?\({kind}:|\d+ {kind}s?:)")
    return any(far.search(line) for line in text.splitlines())


def verdict(tag: str, nothing: str) -> str:
    """The lane rule: a count or ranking may change, and so may a brief whose old path found nothing."""
    return "allowed" if tag in ("count", "ranking") or nothing else "NOT allowed"


def changed_lines(old: str, new: str) -> tuple[list[str], list[str]]:
    a, b = old.splitlines(), new.splitlines()
    sa, sb = set(a), set(b)
    return [x for x in a if x not in sb], [x for x in b if x not in sa]


_SHAPE = re.compile(r"\b([A-Z]{2,4}-\d+|D-\d+|[0-9a-f]{10}|docs/[\w/.-]+|\d+)\b")


def shape(line: str) -> str:
    """A changed line with its keys, shas, paths and numbers read ``#``: lines of one cause group together."""
    return _SHAPE.sub("#", line)[:110]


@dataclass
class Change:
    question: str
    tag: str
    source: str
    arm: str
    nothing: str
    verdict: str
    gone: list[str]
    new: list[str]


def compare(
    qs: list[Question], base: dict[int, Any], head: dict[int, Any]
) -> tuple[list[Change], Counter[Any]]:
    changes: list[Change] = []
    totals: Counter[Any] = Counter()
    for i, q in enumerate(qs):
        for arm in ARMS:
            old, new = base[i][arm], head[i][arm]
            totals[(arm, q.tag, "briefs")] += 1
            if old == new:
                continue
            nothing = found_nothing(*old)
            v = verdict(q.tag, nothing)
            totals[(arm, q.tag, v)] += 1
            gone, added = changed_lines(old[0], new[0])
            changes.append(Change(q.text, q.tag, q.source, arm, nothing, v, gone, added))
    return changes, totals


def compare_replay(
    convs: list[tuple[str, str, list[dict[str, Any]], list[str]]],
    base: dict[int, Any],
    head: dict[int, Any],
    at: int,
) -> tuple[list[Change], dict[str, int]]:
    out: list[Change] = []
    stats = {"conversations": len(convs), "calls": 0, "base=recorded": 0, "head=recorded": 0, "head=base": 0}
    for k, (name, arm, inputs, recorded) in enumerate(convs):
        b, h = base[at + k]["calls"], head[at + k]["calls"]
        for args, rec, ob, oh in zip(inputs, recorded, b, h, strict=True):
            stats["calls"] += 1
            stats["base=recorded"] += plain(ob[0]) == plain(rec)
            stats["head=recorded"] += plain(oh[0]) == plain(rec)
            if ob == oh:
                stats["head=base"] += 1
                continue
            q = str(args.get("question", json.dumps(args, ensure_ascii=False)))
            tag = tag_of_text(q)
            nothing = found_nothing(*ob)
            gone, added = changed_lines(ob[0], oh[0])
            out.append(
                Change(f"{q}  [{name}]", tag, "replay", arm, nothing, verdict(tag, nothing), gone, added)
            )
    return out, stats


def listing(c: Change) -> str:
    """One changed brief as the list prints it: verdict, arm, tag, why the old one found nothing, the
    question, then its lost and gained lines."""
    nothing = c.nothing or "no"
    lines = [f"{c.verdict} | {c.arm} | {c.tag} | old found nothing: {nothing} | {c.source} | {c.question}"]
    lines += [f"    - {x}" for x in c.gone[:6]] + [f"    + {x}" for x in c.new[:6]]
    return "\n".join(lines) + "\n"


def report(
    qs: list[Question], changes: list[Change], totals: Counter[Any], replay: dict[str, int] | None
) -> int:
    print(f"{len(qs)} questions, {len(qs) * len(ARMS)} briefs per side")
    by_source = Counter(q.source.split("/")[0] for q in qs)
    print("questions by source: " + ", ".join(f"{s} {n}" for s, n in sorted(by_source.items())))
    print(f"{'arm':4}{'tag':9}{'briefs':>8}{'changed':>9}{'allowed':>9}{'NOT':>6}")
    for arm in ARMS:
        for tag in TAGS:
            n = totals[(arm, tag, "briefs")]
            ok, bad = totals[(arm, tag, "allowed")], totals[(arm, tag, "NOT allowed")]
            print(f"{arm:4}{tag:9}{n:>8}{ok + bad:>9}{ok:>9}{bad:>6}")
    if replay is not None:
        print("replay: " + ", ".join(f"{k} {v}" for k, v in replay.items()))
    why = Counter(c.nothing or c.tag for c in changes if c.verdict == "allowed")
    print("allowed changes by reason: " + ", ".join(f"{k} {v}" for k, v in why.most_common()))
    refused = [c for c in changes if c.verdict != "allowed"]
    groups: dict[str, list[Change]] = defaultdict(list)
    for c in refused:
        key = shape((c.new or c.gone or ["(only line order)"])[0])
        groups[key].append(c)
    print(
        f"\n{len(changes)} changed briefs, {len(refused)} NOT allowed, in {len(groups)} groups by first line"
    )
    for key, cs in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        print(f"\n[{len(cs)}] {key}")
        for c in cs[:3]:
            print(f"  {c.arm} {c.tag} {c.source}: {c.question}")
    return 1 if refused else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--base", default=BASE, help="the baseline revision (its src, by git archive)")
    ap.add_argument("--head", type=Path, default=ROOT / "src", help="the src folder under test")
    ap.add_argument("--store", type=Path, default=STORE, help="world v2's store (copied, never written)")
    ap.add_argument("--per-template", type=int, default=12, help="anchors per template beyond the sweep")
    ap.add_argument("--limit", type=int, help="at most this many questions")
    ap.add_argument("--jobs", type=int, default=8, help="processes per side")
    ap.add_argument("--replay", action="store_true", help="also replay the pilot transcripts' brief calls")
    ap.add_argument("--out", type=Path, default=SCRATCH / "brief-v2-diff.json", help="every change, as JSON")
    ap.add_argument("--worker", type=Path, help=argparse.SUPPRESS)
    ap.add_argument("--worker-out", type=Path, help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    os.chdir(ROOT)
    store = args.store.expanduser().resolve()
    if args.worker is not None:
        work(json.loads(args.worker.read_text(encoding="utf-8")), store, args.worker_out)
        return 0
    started = time.monotonic()
    qs = all_questions(args.per_template)[: args.limit]
    jobs: list[dict[str, Any]] = [{"i": i, "kind": "question", "question": q.text} for i, q in enumerate(qs)]
    convs = list(recorded_conversations(ROOT / "bench" / "results")) if args.replay else []
    at = len(jobs)
    jobs += [{"i": at + k, "kind": "replay", "arm": c[1], "calls": c[2]} for k, c in enumerate(convs)]
    SCRATCH.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="v2diff-run-", dir=SCRATCH) as tmp:
        work_dir = Path(tmp)
        base_src = baseline_tree(args.base, SCRATCH / f"base-{args.base}")
        with _parallel() as pool:
            fb = pool.submit(run_side, "base", base_src, jobs, args.jobs, work_dir)
            fh = pool.submit(run_side, "head", args.head.resolve(), jobs, args.jobs, work_dir)
            base, head = fb.result(), fh.result()
    changes, totals = compare(qs, base, head)
    replay = None
    if convs:
        more, replay = compare_replay(convs, base, head, at)
        changes += more
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps([c.__dict__ for c in changes], indent=1, ensure_ascii=False), encoding="utf-8"
    )
    listed = args.out.with_name(args.out.stem + "-changes.txt")
    listed.write_text("".join(map(listing, changes)), encoding="utf-8")
    code = report(qs, changes, totals, replay)
    print(f"\nevery change: {args.out} and {listed}  ({time.monotonic() - started:.0f} s)")
    return code


def _parallel() -> Any:
    from concurrent.futures import ThreadPoolExecutor

    return ThreadPoolExecutor(max_workers=2)


if __name__ == "__main__":
    raise SystemExit(main())
