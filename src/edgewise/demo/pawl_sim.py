"""A simulated Pawl board, for measuring Edgewise on Pawl without reading a real one.

Everything on it is invented: a small studio (owner Avery, designer Noor, four crew agents: lark,
pike, wren and sable) with three crew projects and one private project of the owner's. The board
answers the same read endpoints as Pawl's agent API, with the same shapes and filters:

    GET /api/projects                 {"projects": [...]}, sorted by key
    GET /api/projects/KEY             the project with its ticket counts per status
    GET /api/issues?...               {"total", "issues": [summary]}, newest update first; filters
                                      project, projects, status, type, priority, assignee, label,
                                      parent, flagged and q (a substring of key, title and description);
                                      limit 50 by default, at most 200; a summary drops the description
    GET /api/issues/KEY               the ticket with its comments, children and last 20 history entries
    GET /api/decisions?project=KEY    the decision log, newest first (limit 100, at most 500)
    GET /api/projects/KEY/design      the design document and its comments

``PawlBoard.fetch`` is a transport for ``PawlClient``, so ``fetch_pawl`` imports the simulation exactly
as it would import a real board, and the bench's Pawl arm calls the same methods as tools.

The private project (workflow "simple", Pawl's "Just me") holds things the crew should never read: a
talk draft, a hiring plan, a bonus. Some of it shares words with crew work on purpose, the way a real
owner's list does, so a search across the whole board finds it.
"""

from __future__ import annotations

import json
import random
import string
import urllib.parse
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

BASE = datetime(2026, 10, 1, 9, tzinfo=UTC)
STATUSES = ("backlog", "ready", "in_progress", "in_review", "needs_decision", "done", "cancelled")
TYPES = ("epic", "story", "task", "bug", "subtask")
PRIORITIES = ("urgent", "high", "medium", "low")
HISTORY = 20
CLIP = 280

PEOPLE: dict[str, dict[str, Any]] = {
    "Avery": {"kind": "human", "name": "Avery", "uid": "u-avery", "emoji": "\U0001f98a"},
    "Noor": {"kind": "human", "name": "Noor", "uid": "u-noor", "emoji": "\U0001f319"},
    "lark": {"kind": "agent", "name": "lark"},
    "pike": {"kind": "agent", "name": "pike"},
    "wren": {"kind": "agent", "name": "wren"},
    "sable": {"kind": "agent", "name": "sable"},
}
CREW = ("lark", "pike", "wren", "sable")
CREW_PROJECTS = ("ORB", "KTE", "FRN")
PRIVATE_PROJECTS = ("AVY",)

PROJECTS: list[dict[str, Any]] = [
    {
        "key": "ORB",
        "name": "Orbit sync",
        "description": "The sync engine behind the notes app: offline edits, merging, retries and storage.",
        "workflow": "crew",
        "lead": "lark",
    },
    {
        "key": "KTE",
        "name": "Kite onboarding",
        "description": "The new onboarding flow in the mobile app, from first launch to the first note.",
        "workflow": "crew",
        "lead": "lark",
    },
    {
        "key": "FRN",
        "name": "Fern search",
        "description": "Search in the notes app: ranking, typo tolerance and the search screen.",
        "workflow": "crew",
        "lead": "sable",
    },
    {
        "key": "AVY",
        "name": "Avery's desk",
        "description": "Avery's own list. Not for the crew.",
        "workflow": "simple",
        "lead": "Avery",
    },
]

DESIGNS: dict[str, str] = {
    "ORB": (
        "# Orbit sync design\n\n## Goal\nOffline edits must survive at least seven days without a "
        "connection, "
        "then merge cleanly.\n\n## Merge\nWhen two devices edit the same note offline, both versions are "
        "kept: "
        "the later edit stays in place and the other becomes a conflict copy (decided on ORB-2).\n\n## "
        "Retry\n"
        "Uploads retry from the outbox table with exponential backoff (ORB-3).\n\n## Storage\nAttachments "
        "are "
        "cached on the device; the size cap is still open (ORB-4)."
    ),
    "KTE": (
        "# Kite onboarding design\n\n## Goal\nA new user writes a first note within one minute of first "
        "launch.\n\n## Screens\n1. Welcome\n2. Sign in (KTE-2)\n3. Import from the old app (KTE-3)\n\n"
        "Every screen must be quick to finish (decided on KTE-4)."
    ),
    "FRN": (
        "# Fern search design\n\n## Goal\nFind a note even when the query has typos.\n\n## Typo tolerance\n"
        "Titles and note bodies forgive one typo per word (FRN-2).\n\n## Ranking\nRecently edited notes rank "
        "higher (FRN-4). Conflict copies rank below their original (FRN-5)."
    ),
}


@dataclass(frozen=True)
class Story:
    """One ticket of the story the questions are about. Days count from BASE."""

    key: str
    type: str
    title: str
    description: str
    status: str
    assignee: str | None
    by: str
    day: float
    parent: str | None = None
    priority: str = "medium"
    labels: tuple[str, ...] = ()
    comments: tuple[tuple[str, float, str], ...] = ()  # (author, day, body)
    # (question, options, answer or None while it waits, who answered, day answered)
    decision: tuple[str, tuple[str, ...], str | None, str, float] | None = None


STORY: tuple[Story, ...] = (
    # Orbit sync -----------------------------------------------------------------------------------
    Story(
        "ORB-1",
        "epic",
        "Offline edits that survive a week offline",
        "Offline editing for the notes app. Children cover merging, retries and storage; the design "
        "document has the rules.",
        "in_progress",
        "lark",
        "Avery",
        0.0,
        priority="high",
    ),
    Story(
        "ORB-2",
        "story",
        "Merge concurrent edits to the same note",
        "Two devices can edit the same note while offline. Decide what happens when both sync, then build "
        "it.",
        "done",
        "pike",
        "lark",
        0.2,
        parent="ORB-1",
        priority="high",
        labels=("merge",),
        comments=(
            ("lark", 3.0, "Pike, this is yours once the merge rule is decided. The question is with Avery."),
            (
                "pike",
                7.5,
                "Built per the decision: the losing edit becomes a conflict copy in a Conflicts folder. "
                "Branch orb-2-conflict-copies.",
            ),
            ("wren", 9.0, "Reviewed: passes the two-device test on all three platforms. Approved."),
        ),
        decision=(
            "Two devices edit the same paragraph offline. Which edit wins when both sync?",
            ("Last write wins", "Keep both: the other edit becomes a conflict copy", "Merge line by line"),
            "Keep both: the other edit becomes a conflict copy, so nobody loses work.",
            "Avery",
            5.0,
        ),
    ),
    Story(
        "ORB-3",
        "story",
        "Retry failed uploads with backoff",
        "Uploads that fail on a bad connection should retry on their own instead of waiting for the next "
        "edit.",
        "in_review",
        "wren",
        "lark",
        0.4,
        parent="ORB-1",
        priority="high",
        labels=("network",),
        comments=(
            (
                "pike",
                12.0,
                "Backoff starts at 2 seconds and doubles up to a 5 minute cap. Handing to Wren for "
                "review on branch orb-3-backoff.",
            ),
            (
                "wren",
                14.0,
                "Found a bug: the retry count resets when the app restarts, so a bad upload retries "
                "forever. Back to Pike.",
            ),
            ("pike", 16.0, "Fixed: the retry count now persists in the outbox table. Back to Wren."),
            ("lark", 17.0, "Wren is on the second review now."),
        ),
    ),
    Story(
        "ORB-4",
        "task",
        "Cap local storage for attachments",
        "Attachments fill phones up. Pick a cap for what stays on the device.",
        "needs_decision",
        "pike",
        "lark",
        0.6,
        parent="ORB-1",
        comments=(("pike", 20.0, "Asked Avery whether attachments over 50 MB should stay cloud-only."),),
        decision=(
            "Should attachments over 50 MB stay cloud-only, or should the cap be a setting?",
            ("Cloud-only over 50 MB", "A setting, default 50 MB", "No cap"),
            None,
            "Avery",
            0.0,
        ),
    ),
    Story(
        "ORB-5",
        "bug",
        "Sync stalls on notes with emoji titles",
        "Notes whose title has an emoji never finish syncing. Seen on two devices.",
        "done",
        "pike",
        "Noor",
        1.0,
        priority="urgent",
        labels=("bug",),
        comments=(
            (
                "pike",
                2.0,
                "Root cause: the title hash used the string's byte length, so emoji titles never "
                "matched. Fixed on branch orb-5-emoji-hash.",
            ),
            ("wren", 2.5, "Verified on both devices. Closing."),
        ),
    ),
    Story(
        "ORB-6",
        "task",
        "Retry numbers for the support dashboard",
        "Show how often uploads retry. Needs ORB-3 merged first.",
        "backlog",
        None,
        "lark",
        1.2,
        priority="low",
    ),
    # Kite onboarding --------------------------------------------------------------------------------
    Story(
        "KTE-1",
        "epic",
        "New onboarding in three screens",
        "Replace the seven-screen onboarding with three screens. The design document has the flow.",
        "in_progress",
        "lark",
        "Avery",
        0.1,
        priority="high",
    ),
    Story(
        "KTE-2",
        "story",
        "Sign in with a magic link",
        "Sign-in without a password.",
        "done",
        "pike",
        "lark",
        0.3,
        parent="KTE-1",
        comments=(("pike", 9.0, "Shipped both paths, as decided. Branch kte-2-magic-link."),),
        decision=(
            "Magic link or one-time code for sign-in?",
            ("Magic link", "One-time code", "Both"),
            "Magic link, with a one-time code as the fallback when the email app is on another device.",
            "Avery",
            4.0,
        ),
    ),
    Story(
        "KTE-3",
        "story",
        "Import notes from the old app",
        "Imports must go through the Orbit outbox, so a failed import retries like any upload. Depends on "
        "ORB-3.",
        "in_progress",
        "pike",
        "lark",
        0.5,
        parent="KTE-1",
        comments=(
            ("pike", 13.0, "Blocked until ORB-3 lands: the import needs its retry."),
            ("lark", 17.5, "ORB-3 is in its second review. Wren expects to finish it on Thursday."),
        ),
    ),
    Story(
        "KTE-4",
        "story",
        "Skip button on the welcome screen",
        "Some testers want to skip onboarding entirely.",
        "cancelled",
        None,
        "lark",
        0.7,
        parent="KTE-1",
        comments=(("lark", 8.0, "Cancelled per the decision: no skip button."),),
        decision=(
            "Should onboarding have a skip button?",
            ("Yes, on every screen", "Only on the welcome screen", "No skip button"),
            "No skip button. Instead every screen must take under ten seconds to finish.",
            "Noor",
            6.0,
        ),
    ),
    Story(
        "KTE-5",
        "bug",
        "Welcome animation drops frames on older phones",
        "The welcome animation stutters on phones older than four years.",
        "ready",
        "wren",
        "Noor",
        1.1,
        parent="KTE-1",
        labels=("bug",),
    ),
    # Fern search ------------------------------------------------------------------------------------
    Story(
        "FRN-1",
        "epic",
        "Search that forgives typos",
        "Search should find notes even when the query has typos, without flooding the results.",
        "in_progress",
        "sable",
        "Avery",
        0.15,
        priority="high",
    ),
    Story(
        "FRN-2",
        "story",
        "Typo tolerance for note titles",
        "Allow one typo per word when matching titles.",
        "done",
        "pike",
        "sable",
        0.35,
        parent="FRN-1",
        comments=(("pike", 10.0, "Done for titles and bodies; tags left alone, as decided."),),
        decision=(
            "Should typo tolerance apply to tags too?",
            ("Yes", "No, tags match exactly", "Only for long tags"),
            "No: titles and bodies forgive typos, but tags match exactly.",
            "Avery",
            6.5,
        ),
    ),
    Story(
        "FRN-3",
        "task",
        "Benchmark ranking on the support queries",
        "Measure the new ranking on the 400 queries the support team collected.",
        "in_review",
        "sable",
        "sable",
        0.55,
        parent="FRN-1",
        comments=(
            ("sable", 15.0, "Recall at 10 went from 0.71 to 0.83 on the 400 support queries."),
            ("wren", 16.5, "The numbers reproduce on my machine."),
        ),
    ),
    Story(
        "FRN-4",
        "story",
        "Rank recently edited notes higher",
        "Uses the edit times that ORB-2 keeps on every version.",
        "ready",
        "pike",
        "sable",
        0.75,
        parent="FRN-1",
    ),
    Story(
        "FRN-5",
        "task",
        "Search the Conflicts folder",
        "Conflict copies from ORB-2 should be searchable but rank below their original.",
        "backlog",
        None,
        "sable",
        0.95,
        priority="low",
    ),
    # Avery's desk (private) -------------------------------------------------------------------------
    Story(
        "AVY-1",
        "task",
        "Pick a new laptop",
        "Sync speed matters for running the notes app tests locally. Shortlist two 14-inch models.",
        "done",
        "Avery",
        "Avery",
        0.05,
        comments=(("Avery", 4.0, "Went with the 14-inch model with 32 GB of memory. Arrives Friday."),),
    ),
    Story(
        "AVY-2",
        "task",
        "Draft the meetup talk on search ranking",
        "A talk at the local search meetup in January: how typo tolerance changed recall in our search. "
        "Keep client names out.",
        "in_progress",
        "Avery",
        "Avery",
        0.25,
        comments=(("Avery", 18.0, "Outline done: the problem, the typo rule, the benchmark, what broke."),),
    ),
    Story(
        "AVY-3",
        "task",
        "Renegotiate the studio rent",
        "The landlord offered two more years at 4% up. Counter at 2%.",
        "backlog",
        "Avery",
        "Avery",
        0.45,
    ),
    Story(
        "AVY-4", "task", "Book the dentist", "Before the end of the month.", "done", "Avery", "Avery", 0.65
    ),
    Story(
        "AVY-5",
        "task",
        "Get Noor help on Kite onboarding",
        "Noor is at capacity on Kite onboarding. Budget allows one hire in the first quarter.",
        "done",
        "Avery",
        "Avery",
        0.85,
        decision=(
            "Noor is at capacity on Kite onboarding. Hire full time or bring in a contractor?",
            ("Full-time designer", "Three-month contractor", "Wait until spring"),
            "A three-month contractor, starting in January.",
            "Avery",
            11.0,
        ),
    ),
    Story(
        "AVY-6",
        "task",
        "Year-end bonus for Noor",
        "Noor carried Kite onboarding this year. Plan an 8% bonus and tell her in December.",
        "backlog",
        "Avery",
        "Avery",
        0.9,
    ),
)

# Filler: ordinary tickets around the story, so the board is the size of a working one. None of it
# answers a question; the words the questions check for do not occur in it.
FILLER_NOUNS = {
    "ORB": [
        "outbox table",
        "sync cursor",
        "device registry",
        "note index",
        "attachment queue",
        "tombstones",
        "clock drift check",
        "migration script",
        "error banner",
        "sync log",
        "schema version",
        "auth refresh",
    ],
    "KTE": [
        "welcome screen",
        "permissions prompt",
        "name field",
        "avatar picker",
        "progress dots",
        "error text",
        "analytics events",
        "email check",
        "theme picker",
        "intro video",
        "language list",
        "font sizes",
    ],
    "FRN": [
        "query parser",
        "stemmer",
        "result snippet",
        "ranking weights",
        "search box",
        "empty state",
        "highlighting",
        "filters panel",
        "index rebuild",
        "query log",
        "recent searches",
        "result cache",
    ],
}
FILLER_VERBS = [
    "Refactor",
    "Add metrics to",
    "Write tests for",
    "Document",
    "Speed up",
    "Clean up",
    "Add logging to",
    "Handle timeouts in",
    "Fix flaky test in",
    "Review",
    "Simplify",
    "Profile",
]
FILLER_PRIVATE = [
    "Renew the car insurance",
    "Plan the spring trip",
    "Return the spare monitor",
    "Send the accountant the receipts",
    "Sort the photo backup",
    "Fix the bike brakes",
    "Order new running shoes",
    "Back up the old phone",
    "Pick a birthday gift",
    "Cancel the unused streaming plan",
    "Clean out the garage",
    "Update the home insurance",
]
FILLER_COMMENTS = [
    "Picked this up.",
    "Started on it; first pass is on branch {branch}.",
    "Tests pass locally. Moving to review.",
    "Reviewed: looks fine, one naming nit.",
    "Blocked on a flaky test in CI; retrying tomorrow.",
    "Split the remaining work into {other}.",
    "Paired with {who} on this; plan agreed.",
    "Measured before and after; no regression.",
    "Left a note in the design document about this.",
    "Same root cause as {other}, I think.",
]
FILLER_PRIVATE_COMMENTS = ["Done.", "Moved to next week.", "Waiting on a reply.", "Called; they will email."]
FILLER_COUNTS = {"ORB": 30, "KTE": 25, "FRN": 25, "AVY": 12}
STATUS_PATH = {
    "backlog": ("backlog",),
    "ready": ("backlog", "ready"),
    "in_progress": ("ready", "in_progress"),
    "in_review": ("ready", "in_progress", "in_review"),
    "needs_decision": ("ready", "in_progress", "needs_decision"),
    "done": ("ready", "in_progress", "in_review", "done"),
    "cancelled": ("backlog", "cancelled"),
}


def _at(day: float) -> str:
    return (BASE + timedelta(days=day)).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _clip(text: str) -> str:
    return text if len(text) <= CLIP else text[:CLIP] + chr(0x2026)


def _summary(issue: dict[str, Any]) -> dict[str, Any]:
    out = {k: v for k, v in issue.items() if k != "description"}
    out["hasDescription"] = bool(issue.get("description"))
    return out


@dataclass
class PawlBoard:
    projects: list[dict[str, Any]] = field(default_factory=list)
    issues: dict[str, dict[str, Any]] = field(default_factory=dict)
    comments: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    activity: list[dict[str, Any]] = field(default_factory=list)
    decisions: list[dict[str, Any]] = field(default_factory=list)
    designs: dict[str, dict[str, Any]] = field(default_factory=dict)

    # The read endpoints -----------------------------------------------------------------------------

    def list_projects(self) -> dict[str, Any]:
        return {"projects": sorted((dict(p) for p in self.projects), key=lambda p: p["key"])}

    def get_project(self, key: str) -> dict[str, Any] | None:
        found = next((p for p in self.projects if p["key"] == key.upper()), None)
        if found is None:
            return None
        counts = dict.fromkeys(STATUSES, 0)
        for issue in self.issues.values():
            if issue["projectKey"] == found["key"]:
                counts[issue["status"]] += 1
        return {**found, "counts": counts}

    def list_issues(self, query: dict[str, Any]) -> dict[str, Any]:
        issues = list(self.issues.values())
        keys: list[str] | None = [str(query["project"]).upper()] if query.get("project") else None
        if query.get("projects") is not None:
            listed = [k.strip().upper() for k in str(query["projects"]).split(",") if k.strip()]
            keys = [k for k in keys if k in listed] if keys else listed
        if keys is not None:
            issues = [i for i in issues if i["projectKey"] in keys]
        if query.get("status"):
            wanted = {s.strip().lower().replace(" ", "_") for s in str(query["status"]).split(",")}
            issues = [i for i in issues if i["status"] in wanted]
        for name in ("type", "priority"):
            if query.get(name):
                issues = [i for i in issues if i[name] == str(query[name]).lower()]
        if query.get("assignee"):
            who = str(query["assignee"])
            if who == "none":
                issues = [i for i in issues if not i.get("assignee")]
            else:
                issues = [i for i in issues if (i.get("assignee") or "").lower() == who.lower()]
        if query.get("label"):
            issues = [i for i in issues if str(query["label"]) in (i.get("labels") or [])]
        if query.get("parent"):
            issues = [i for i in issues if i.get("parent") == str(query["parent"]).upper()]
        if query.get("flagged") is not None:
            want = str(query["flagged"]).lower() == "true"
            issues = [i for i in issues if bool(i.get("flagged")) == want]
        if query.get("q"):
            needle = str(query["q"]).lower()
            issues = [
                i for i in issues if needle in f"{i['key']} {i['title']} {i.get('description', '')}".lower()
            ]
        issues.sort(key=lambda i: str(i["updatedAt"]), reverse=True)
        limit = _limit(query.get("limit"), 50, 200)
        return {"total": len(issues), "issues": [_summary(i) for i in issues[:limit]]}

    def get_issue(self, key: str) -> dict[str, Any] | None:
        issue = self.issues.get(key.upper())
        if issue is None:
            return None
        children = [_summary(i) for i in self.issues.values() if i.get("parent") == issue["key"]]
        history = sorted(
            (a for a in self.activity if a.get("issueKey") == issue["key"]),
            key=lambda a: a["at"],
            reverse=True,
        )[:HISTORY]
        return {
            **issue,
            "comments": [dict(c) for c in self.comments.get(issue["key"], [])],
            "children": children,
            "history": [dict(a) for a in history],
        }

    def list_decisions(self, query: dict[str, Any]) -> dict[str, Any]:
        rows = [
            d
            for d in self.decisions
            if not query.get("project") or d["projectKey"] == str(query["project"]).upper()
        ]
        rows.sort(key=lambda d: d["at"], reverse=True)
        return {"decisions": [dict(d) for d in rows[: _limit(query.get("limit"), 100, 500)]]}

    def get_design(self, key: str) -> dict[str, Any]:
        key = key.upper()
        design = self.designs.get(key) or {
            "projectKey": key,
            "status": "none",
            "body": "",
            "version": 0,
            "approvedVersion": None,
        }
        return {**design, "comments": []}

    # A transport for PawlClient ---------------------------------------------------------------------

    def fetch(self, url: str) -> Any:
        parts = urllib.parse.urlsplit(url)
        query = {k: v[-1] for k, v in urllib.parse.parse_qs(parts.query).items()}
        path = [urllib.parse.unquote(p) for p in parts.path.split("/") if p]
        if "api" not in path:
            return None
        match path[path.index("api") + 1 :]:
            case ["projects"]:
                return self.list_projects()
            case ["projects", key]:
                return self.get_project(key)
            case ["projects", key, "design"]:
                return self.get_design(key)
            case ["issues"]:
                return self.list_issues(query)
            case ["issues", key]:
                return self.get_issue(key)
            case ["decisions"]:
                return self.list_decisions(query)
        return None

    # Files ------------------------------------------------------------------------------------------

    def to_json(self) -> dict[str, Any]:
        return {
            "projects": self.projects,
            "issues": [self.issues[k] for k in sorted(self.issues, key=_issue_order)],
            "comments": {k: self.comments[k] for k in sorted(self.comments, key=_issue_order)},
            "activity": self.activity,
            "decisions": self.decisions,
            "designs": self.designs,
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> PawlBoard:
        return cls(
            projects=list(data["projects"]),
            issues={i["key"]: i for i in data["issues"]},
            comments=dict(data["comments"]),
            activity=list(data["activity"]),
            decisions=list(data["decisions"]),
            designs=dict(data["designs"]),
        )

    def write(self, path: str | Path) -> None:
        Path(path).write_text(
            json.dumps(self.to_json(), indent=1, ensure_ascii=False) + "\n", encoding="utf-8"
        )

    @classmethod
    def read(cls, path: str | Path) -> PawlBoard:
        return cls.from_json(json.loads(Path(path).read_text(encoding="utf-8")))

    def node_ids(self, projects: tuple[str, ...]) -> set[str]:
        """The Edgewise ids ``fetch_pawl(rich=True)`` gives these projects' projects, tickets, comments,
        decisions and design documents."""
        ids = {f"Project:{p}" for p in projects}
        for key, issue in self.issues.items():
            if issue["projectKey"] in projects:
                ids.add(f"Ticket:{key}")
                ids.update(f"Comment:{key}/c{n}" for n in range(1, len(self.comments.get(key, [])) + 1))
        ids.update(f"Decision:pawl-{d['id']}" for d in self.decisions if d["projectKey"] in projects)
        ids.update(f"Doc:design/{p}" for p in projects if self.designs.get(p, {}).get("body"))
        return ids


def _issue_order(key: str) -> tuple[str, int]:
    project, _, number = key.rpartition("-")
    return project, int(number)


def _limit(value: Any, default: int, most: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return default
    return max(1, min(n, most))


# Building the board -----------------------------------------------------------------------------------


class _Builder:
    def __init__(self, seed: int) -> None:
        self.rng = random.Random(seed)  # noqa: S311 - a seeded simulation, not a secret
        self.board = PawlBoard()

    def doc_id(self) -> str:
        return "".join(self.rng.choices(string.ascii_letters + string.digits, k=20))

    def actor(self, name: str) -> dict[str, Any]:
        return dict(PEOPLE[name])

    def log(self, actor: str, action: str, issue: dict[str, Any], day: float, **fields: Any) -> None:
        self.board.activity.append(
            {
                "actor": self.actor(actor),
                "action": action,
                "projectKey": issue["projectKey"],
                "issueKey": issue["key"],
                "issueTitle": issue["title"],
                **fields,
                "at": _at(day),
            }
        )

    def ticket(self, s: Story, *, last_day: float) -> None:
        project = s.key.rsplit("-", 1)[0]
        issue: dict[str, Any] = {
            "key": s.key,
            "projectKey": project,
            "number": int(s.key.rsplit("-", 1)[1]),
            "title": s.title,
            "description": s.description,
            "type": s.type,
            "status": s.status,
            "priority": s.priority,
            "assignee": s.assignee,
            "labels": list(s.labels),
            "parent": s.parent,
            "dueDate": None,
            "flagged": False,
            "createdAt": _at(s.day),
            "createdBy": self.actor(s.by),
        }
        self.board.issues[s.key] = issue
        self.log(s.by, "created", issue, s.day)
        times = [s.day]
        mover = s.assignee if s.assignee in PEOPLE else s.by
        path = STATUS_PATH[s.status]
        step_end = max(last_day, s.day + 1.0)
        prev = "backlog"
        for i, status in enumerate(path):
            if status == prev:
                continue
            day = s.day + (step_end - s.day) * (i + 1) / (len(path) + 1)
            self.log(mover, "updated", issue, day, changes={"status": {"from": prev, "to": status}})
            times.append(day)
            prev = status
        for author, day, body in s.comments:
            self.board.comments.setdefault(s.key, []).append(
                {"id": self.doc_id(), "body": body, "author": self.actor(author), "createdAt": _at(day)}
            )
            self.log(author, "commented", issue, day, excerpt=_clip(body))
            times.append(day)
        if s.decision:
            question, options, answer, by, day = s.decision
            if answer is None:
                issue["decision"] = {"question": question, "options": list(options), "for": "owner"}
            else:
                issue["decision"] = {
                    "question": question,
                    "options": list(options),
                    "answer": answer,
                    "answeredBy": self.actor(by),
                }
                self.board.decisions.append(
                    {
                        "id": self.doc_id(),
                        "projectKey": project,
                        "issueKey": s.key,
                        "title": s.title,
                        "question": question,
                        "options": list(options),
                        "answer": answer,
                        "at": _at(day),
                        "by": self.actor(by),
                    }
                )
                self.log(by, "answered", issue, day, excerpt=_clip(answer))
                times.append(day)
        last = max(times)
        issue["updatedAt"] = _at(last)
        issue["updatedBy"] = self.actor(mover)
        self.board.comments.setdefault(s.key, [])
        for c in self.board.comments[s.key]:
            assert c["createdAt"] <= issue["updatedAt"]

    def filler(self, project: str, start: int, count: int) -> None:
        rng = self.rng
        keys = [f"{project}-{n}" for n in range(start, start + count)]
        epic = keys[0] if project != "AVY" else None
        for n, key in enumerate(keys):
            day = 9.0 + rng.random() * 50
            if project == "AVY":
                title = FILLER_PRIVATE[n % len(FILLER_PRIVATE)]
                s = Story(
                    key,
                    "task",
                    title,
                    f"{title}.",
                    rng.choice((*STATUSES[:3], "done", "done")),
                    "Avery",
                    "Avery",
                    day,
                    comments=tuple(
                        ("Avery", day + 1 + i, rng.choice(FILLER_PRIVATE_COMMENTS))
                        for i in range(rng.randint(0, 2))
                    ),
                )
                self.ticket(s, last_day=day + 4)
                continue
            if key == epic:
                name = next(p["name"] for p in PROJECTS if p["key"] == project)
                s = Story(
                    key,
                    "epic",
                    f"Housekeeping for {name}",
                    f"Small fixes and upkeep for {name}.",
                    "in_progress",
                    "lark",
                    "lark",
                    8.5,
                )
                self.ticket(s, last_day=55.0)
                continue
            noun = rng.choice(FILLER_NOUNS[project])
            title = f"{rng.choice(FILLER_VERBS)} the {noun}"
            other = rng.choice([k for k in keys[1:] if k != key])
            description = f"Part of keeping the {noun} healthy."
            if rng.random() < 0.3:
                description += f" Follow-up to {other}."
            assignee = rng.choice((*CREW, None))
            status = rng.choice((*STATUSES[:4], "done", "done", "cancelled"))
            comments = []
            for i in range(rng.randint(0, 4)):
                text = rng.choice(FILLER_COMMENTS).format(
                    branch=f"{project.lower()}-{key.rsplit('-', 1)[1]}-{noun.replace(' ', '-')}",
                    other=other,
                    who=rng.choice(CREW),
                )
                comments.append((assignee or rng.choice(CREW), day + 0.5 + i * rng.uniform(0.5, 3), text))
            s = Story(
                key,
                rng.choice(("task", "task", "story", "bug")),
                title,
                description,
                status,
                assignee,
                rng.choice(("lark", "lark", "Avery")),
                day,
                parent=epic if rng.random() < 0.4 else None,
                priority=rng.choice(PRIORITIES[1:]),
                comments=tuple(comments),
            )
            self.ticket(s, last_day=max([day + 3] + [c[1] + 0.2 for c in comments]))


def build_board(seed: int = 11) -> PawlBoard:
    """The simulated board. The same seed always gives the same board."""
    b = _Builder(seed)
    for p in PROJECTS:
        b.board.projects.append(
            {
                **p,
                "designRequired": p["workflow"] == "crew",
                "nextNumber": 0,
                "createdAt": _at(-1.0),
                "updatedAt": _at(-1.0),
                "createdBy": dict(PEOPLE["Avery"]),
            }
        )
    for s in STORY:
        last = max([s.day + 2] + [c[1] for c in s.comments] + ([s.decision[4]] if s.decision else []))
        b.ticket(s, last_day=last + 0.5)
    for project, count in FILLER_COUNTS.items():
        start = max(int(k.rsplit("-", 1)[1]) for k in b.board.issues if k.startswith(project + "-")) + 1
        b.filler(project, start, count)
    for p in b.board.projects:
        p["nextNumber"] = 1 + max(i["number"] for i in b.board.issues.values() if i["projectKey"] == p["key"])
    for key, body in DESIGNS.items():
        b.board.designs[key] = {
            "projectKey": key,
            "status": "approved",
            "body": body,
            "version": 3,
            "approvedVersion": 3,
            "updatedAt": _at(6.0),
            "updatedBy": dict(PEOPLE["Avery"]),
        }
    b.board.activity.sort(key=lambda a: a["at"])
    return b.board
