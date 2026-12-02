"""Import a Pawl board, read-only, through Pawl's agent API.

The client can only send GET requests. It reads:

    GET /api/projects                          projects
    GET /api/issues?project=KEY&limit=200      ticket summaries (by status when a project has more)
    GET /api/issues/KEY-N                      each ticket with its description
    GET /api/decisions?project=KEY&limit=500   the decision log
    GET /api/projects/KEY/design               the project's design document, if it has one

and maps them onto the default schema:

    project                -> Project (key, name, summary = description)
    issue                  -> Ticket (key, title, body = description, status, priority, created, updated)
    assignee, createdBy    -> Person (handle from the name; role from the actor record: human, agent,
                              or unknown for a name seen only as an assignee), ASSIGNED_TO and REPORTED_BY
    issue.parent           -> RELATES_TO (child to parent)
    a key in a description -> RELATES_TO (the mention to the mentioned ticket)
    decision log entry     -> Decision (text = question and answer), DECIDED_IN its ticket,
                              DECIDED_BY whoever answered
    design document        -> Doc (path design/KEY), IN_PROJECT

Pawl has no blocking or duplicate links and no commits, so those relationship types stay empty.

With ``rich=True`` the board maps onto pawl.schema.toml instead, which keeps more of Pawl's shape:
comments become Comment nodes (id ``KEY/cN``, in the order Pawl returns them) with COMMENT_ON their
ticket and WRITTEN_BY their author, a parent is CHILD_OF, a key named in a description or a comment is
MENTIONS, a ticket keeps its type, a project its workflow, and a decision its question and answer
apart.
The store must live outside any git repository (``--out`` is refused inside one), because nothing
from a real board may be committed.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..graphio import Workspace

ISSUE_KEY = re.compile(r"\b([A-Z][A-Z0-9]{1,9}-\d+)\b")
STATUSES = ["backlog", "ready", "in_progress", "in_review", "needs_decision", "done", "cancelled"]
PAGE = 200

Fetch = Callable[[str], Any]


class PawlError(RuntimeError):
    pass


class PawlClient:
    """A read-only Pawl API client. ``fetch`` is injectable so tests use made-up fixtures."""

    def __init__(self, base_url: str, key: str, *, fetch: Fetch | None = None, timeout: float = 30.0) -> None:
        if not base_url.startswith(("https://", "http://127.0.0.1", "http://localhost")):
            raise PawlError("PAWL_URL must be https (or a local address)")
        if not key:
            raise PawlError("PAWL_KEY is not set")
        self._base = base_url.rstrip("/")
        self._key = key
        self._timeout = timeout
        self._fetch = fetch or self._http

    def _http(self, url: str) -> Any:
        req = urllib.request.Request(  # noqa: S310 - the scheme is checked in __init__
            url, method="GET", headers={"Authorization": f"Bearer {self._key}", "Accept": "application/json"}
        )
        try:
            with urllib.request.urlopen(req, timeout=self._timeout) as resp:  # noqa: S310
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            raise PawlError(f"Pawl answered {e.code} for {urllib.parse.urlsplit(url).path}") from None

    def get(self, path: str, **params: Any) -> Any:
        query = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
        return self._fetch(f"{self._base}{path}" + (f"?{query}" if query else ""))


def _handle(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug or "unknown"


def _actor(value: Any) -> tuple[str, str, str] | None:
    """(handle, name, role) for an assignee string or an actor object."""
    if not value:
        return None
    if isinstance(value, str):
        if value.startswith("person:"):
            uid = value.split(":", 1)[1]
            return f"person-{_handle(uid)[:8]}", f"Person {uid[:8]}", "human"
        return _handle(value), value, "unknown"
    if isinstance(value, dict) and value.get("name"):
        name = str(value["name"])
        return _handle(name), name, "human" if value.get("kind") == "human" else "agent"
    return None


def _time(value: Any) -> Any:
    """Pawl sends ISO strings; a Firestore-style {"_seconds": n} is converted; anything else is dropped."""
    if isinstance(value, str) and value:
        return value
    if isinstance(value, dict):
        seconds = value.get("_seconds", value.get("seconds"))
        if isinstance(seconds, int | float):
            return datetime.fromtimestamp(seconds, UTC)
    return None


def _issues(client: PawlClient, project: str) -> list[dict[str, Any]]:
    first = client.get("/api/issues", project=project, limit=PAGE) or {}
    issues = list(first.get("issues", []))
    if int(first.get("total", len(issues))) > len(issues):
        issues = []
        for status in STATUSES:
            page = client.get("/api/issues", project=project, status=status, limit=PAGE) or {}
            if int(page.get("total", 0)) > PAGE:
                raise PawlError(
                    f"{project} has more than {PAGE} {status} tickets; the importer cannot page them"
                )
            issues.extend(page.get("issues", []))
    return issues


def fetch_pawl(client: PawlClient, projects: list[str] | None = None, *, rich: bool = False) -> Workspace:
    ws = Workspace()
    people: dict[str, tuple[str, str]] = {}

    def person(value: Any) -> str | None:
        found = _actor(value)
        if found is None:
            return None
        handle, name, role = found
        if handle not in people or (people[handle][1] == "unknown" and role != "unknown"):
            people[handle] = (name, role)
        return f"Person:{handle}"

    listed = (client.get("/api/projects") or {}).get("projects", [])
    chosen = [p for p in listed if projects is None or p.get("key") in projects]
    tickets: dict[str, dict[str, Any]] = {}
    for p in chosen:
        key = str(p["key"])
        row = {"key": key, "name": p.get("name") or key, "summary": p.get("description") or None}
        if rich:
            row["workflow"] = p.get("workflow")
        ws.add("Project", row)
        for summary in _issues(client, key):
            full = client.get(f"/api/issues/{summary['key']}") or summary
            tickets[str(full["key"])] = full
        design = client.get(f"/api/projects/{key}/design")
        if design and design.get("body"):
            path = f"design/{key}"
            ws.add("Doc", {"path": path, "title": f"{p.get('name') or key} design", "body": design["body"]})
            ws.link("IN_PROJECT", f"Doc:{path}", f"Project:{key}")

    project_keys = {str(p["key"]) for p in chosen}
    related = "MENTIONS" if rich else "RELATES_TO"
    for key, t in sorted(tickets.items()):
        row = {
            "key": key,
            "title": t.get("title") or key,
            "body": t.get("description") or None,
            "status": t.get("status"),
            "priority": t.get("priority"),
            "created": _time(t.get("createdAt")),
            "updated": _time(t.get("updatedAt")),
        }
        if rich:
            row["type"] = t.get("type")
        ws.add("Ticket", row)
        project = t.get("projectKey") or key.rsplit("-", 1)[0]
        if project in project_keys:
            ws.link("IN_PROJECT", f"Ticket:{key}", f"Project:{project}")
        if who := person(t.get("assignee")):
            ws.link("ASSIGNED_TO", f"Ticket:{key}", who)
        if who := person(t.get("createdBy")):
            ws.link("REPORTED_BY", f"Ticket:{key}", who)
        parent = t.get("parent")
        if parent and parent in tickets and parent != key:
            ws.link("CHILD_OF" if rich else "RELATES_TO", f"Ticket:{key}", f"Ticket:{parent}")
        for mentioned in set(ISSUE_KEY.findall(t.get("description") or "")):
            if mentioned in tickets and mentioned != key:
                ws.link(related, f"Ticket:{key}", f"Ticket:{mentioned}")
        if not rich:
            continue
        for n, c in enumerate(t.get("comments") or [], start=1):
            cid = f"{key}/c{n}"
            body = str(c.get("body") or "").strip()
            ws.add("Comment", {"id": cid, "body": body or "(empty)", "at": _time(c.get("createdAt"))})
            ws.link("COMMENT_ON", f"Comment:{cid}", f"Ticket:{key}")
            if who := person(c.get("author")):
                ws.link("WRITTEN_BY", f"Comment:{cid}", who)
            for mentioned in set(ISSUE_KEY.findall(body)):
                if mentioned in tickets:
                    ws.link("MENTIONS", f"Comment:{cid}", f"Ticket:{mentioned}")

    for p in chosen:
        log = client.get("/api/decisions", project=p["key"], limit=500) or {}
        for d in log.get("decisions", []):
            issue = d.get("issueKey")
            if not d.get("id") or issue not in tickets:
                continue
            question = (d.get("question") or "").strip()
            answer = (d.get("answer") or "").strip()
            did = f"pawl-{d['id']}"
            if rich:
                row = {"id": did, "question": question or None, "answer": answer or "(empty)"}
            else:
                text = f"{question}\n\nAnswer: {answer}" if question else answer
                row = {"id": did, "text": text or "(empty)"}
            ws.add("Decision", {**row, "decided_at": _time(d.get("at"))})
            ws.link("DECIDED_IN", f"Decision:{did}", f"Ticket:{issue}")
            if who := person(d.get("by")):
                ws.link("DECIDED_BY", f"Decision:{did}", who)

    for handle, (name, role) in sorted(people.items()):
        ws.add("Person", {"handle": handle, "name": name, "role": role})
    for rel in ws.edges:
        ws.edges[rel] = sorted(set(ws.edges[rel]))
    return ws


def inside_git_repo(path: str | Path) -> Path | None:
    """The repository root if ``path`` would be inside a git working tree."""
    p = Path(path).expanduser().resolve()
    for parent in [p.parent, *p.parent.parents]:
        if (parent / ".git").exists():
            return parent
    return None
