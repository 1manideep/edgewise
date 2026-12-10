"""A Linear team's world: what is read, the graph made of it, the fenced scope, the store and its grant.

    worlds/linear/TEAM/
        raw/           every response as Linear sent it (never a header, never the key)
        store.rl       the store, with the grant's region
        scopes/        member.toml: the team's grant, with every team that is not public fenced
        manifest.json  the source, the counts, the cuts, the digests and the region

The graph uses world v2's labels and links where Linear has the same thing (see linear.schema.toml).

The fence: a team whose visibility is not ``public`` (``private``, or ``restricted`` inside a private
team's boundary) is fenced. The member grant's region starts at the team that was asked for and walks
every link both ways; its exclude starts at each fenced team and takes in everything that points into it
through IN_TEAM and IN_CYCLE: its issues, its cycles and their issues, and every project it shares (a
project shared with a fenced team is fenced whole, which may keep out more than needed and never less).
The team asked for is never fenced from its own grant, even when it is private itself.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .. import idlist, region
from ..demo.generate_v2 import graph_digest
from ..embed import Embedder
from ..graphio import Workspace, canonical
from ..relate_world.build import BuildError, write_workspace_checked
from ..schema import Schema
from ..scope import MAX_START, Scope
from ..store import Store
from . import queries as q
from .fetch import Fetcher, FetchError

SCHEMA_FILE = Path(__file__).with_name("linear.schema.toml")
WORLDS_DIR = Path("worlds") / "linear"
ROLE = "member"
MAX_ISSUES = 2000
REGION_DEPTH = 4
FENCE_LINKS = {"IN_TEAM": "in", "IN_CYCLE": "in"}
RELATION_LINKS = {"blocks": "BLOCKS", "related": "RELATES_TO", "duplicate": "DUPLICATES"}


@dataclass(frozen=True)
class WorldDir:
    root: Path

    @classmethod
    def for_team(cls, team: str, base: Path = WORLDS_DIR) -> WorldDir:
        return cls(base / team)

    @property
    def raw(self) -> Path:
        return self.root / "raw"

    @property
    def store(self) -> Path:
        return self.root / "store.rl"

    @property
    def scopes(self) -> Path:
        return self.root / "scopes"

    @property
    def scope_file(self) -> Path:
        return self.scopes / f"{ROLE}.toml"

    @property
    def manifest(self) -> Path:
        return self.root / "manifest.json"


# Reading ------------------------------------------------------------------------------------------------


@dataclass
class Read:
    """What one read of a team returned: the team, every team the key can see, the team's issues and
    projects, and what was cut."""

    team: dict[str, Any]
    teams: list[dict[str, Any]]
    issues: list[dict[str, Any]]
    projects: list[dict[str, Any]]
    calls: int
    cuts: dict[str, int] = field(default_factory=dict)  # what -> how many were left unread or dropped


def check_team(key: str) -> str:
    if not key or not key.replace("_", "").isalnum() or len(key) > 10:
        raise FetchError(f"{key!r} is not a Linear team key (like ENG)")
    return key.upper()


def read(fetcher: Fetcher, team_key: str, *, max_issues: int = MAX_ISSUES) -> Read:
    """Read the team ``team_key`` names: every visible team (to find it, and to know which are not
    public), its issues, newest change first, up to ``max_issues``, and its projects."""
    want = check_team(team_key)
    teams = list(fetcher.pages("Teams", {}, ("teams",)))
    team = next((t for t in teams if str(t.get("key", "")).upper() == want), None)
    if team is None:
        keys = ", ".join(sorted(str(t.get("key")) for t in teams)) or "none"
        raise FetchError(f"the key sees no team {want}; the teams it sees are {keys}")
    issues = list(fetcher.pages("TeamIssues", {"team": team["id"]}, ("issues",), limit=max_issues))
    projects = list(fetcher.pages("TeamProjects", {"team": team["id"]}, ("team", "projects")))
    cuts: dict[str, int] = {}
    if "TeamIssues" in fetcher.cut:
        cuts["issues past --max-issues"] = 1
    for issue in issues:
        for part in ("labels", "relations", "inverseRelations"):
            if ((issue.get(part) or {}).get("pageInfo") or {}).get("hasNextPage"):
                what = f"issues with more than {q.NESTED} {part}"
                cuts[what] = cuts.get(what, 0) + 1
    return Read(team, teams, issues, projects, fetcher.calls, cuts)


# The graph ----------------------------------------------------------------------------------------------


class _People:
    """Each Linear user once, keyed by display name; a second user with the same display name gets -2."""

    def __init__(self, ws: Workspace) -> None:
        self.ws = ws
        self.by_id: dict[str, str] = {}
        self.taken: set[str] = set()

    def handle(self, user: Mapping[str, Any] | None) -> str | None:
        if not user or not user.get("id"):
            return None
        uid = str(user["id"])
        if uid in self.by_id:
            return self.by_id[uid]
        base = str(user.get("displayName") or user.get("name") or "user").strip() or "user"
        handle, n = base, 1
        while handle in self.taken:
            n += 1
            handle = f"{base}-{n}"
        self.taken.add(handle)
        self.by_id[uid] = handle
        self.ws.add("Person", {"handle": handle, "name": str(user.get("name") or base)})
        return handle


@dataclass
class Graph:
    ws: Workspace
    fenced: list[str]  # the keys of the teams the member grant fences
    stubs: int  # issues of other teams kept with key, title and team only
    skipped_relations: dict[str, int]


def graph(r: Read) -> Graph:
    """The workspace for a read: every node and link, each once."""
    ws = Workspace()
    people = _People(ws)
    teams: dict[str, dict[str, Any]] = {}
    tickets: dict[str, dict[str, Any]] = {}
    projects: dict[str, dict[str, Any]] = {}
    cycles: dict[str, dict[str, Any]] = {}
    labels: set[str] = set()
    links: dict[str, set[tuple[str, str]]] = {}
    skipped: dict[str, int] = {}

    def link(rel: str, a: str, b: str) -> None:
        links.setdefault(rel, set()).add((a, b))

    def team(t: Mapping[str, Any]) -> str:
        key = str(t["key"])
        if key not in teams:
            teams[key] = {
                "key": key,
                "name": str(t.get("name") or key),
                "summary": str(t.get("description") or ""),
                "visibility": str(t.get("visibility") or "private"),  # unknown is treated as fenced
            }
        return key

    for t in r.teams:
        if str(t.get("key")) == str(r.team["key"]):
            team(t)

    def stub(issue: Mapping[str, Any]) -> str:
        key = str(issue["identifier"])
        if key not in tickets:
            tickets[key] = {"key": key, "title": str(issue.get("title") or "")}
            if issue.get("team"):
                link("IN_TEAM", f"Ticket:{key}", f"Team:{team(issue['team'])}")
        return key

    for p in r.projects:
        key = str(p["slugId"])
        status = (p.get("status") or {}).get("name")
        projects[key] = {
            "key": key,
            "name": str(p.get("name") or key),
            "summary": str(p.get("description") or ""),
            "status": str(status or ""),
            "target": str(p.get("targetDate") or ""),
        }
        lead = people.handle(p.get("lead"))
        if lead:
            link("LED_BY", f"Project:{key}", f"Person:{lead}")
        for t in (p.get("teams") or {}).get("nodes") or []:
            link("IN_TEAM", f"Project:{key}", f"Team:{team(t)}")

    for i in r.issues:
        key = str(i["identifier"])
        node = f"Ticket:{key}"
        tickets[key] = {
            "key": key,
            "title": str(i.get("title") or ""),
            "body": str(i.get("description") or ""),
            "status": str((i.get("state") or {}).get("name") or ""),
            "priority": str(i.get("priorityLabel") or ""),
            "created": i.get("createdAt"),
            "updated": i.get("updatedAt"),
        }
        if i.get("estimate") is not None:
            tickets[key]["estimate"] = float(i["estimate"])
        link("IN_TEAM", node, f"Team:{team(i['team'])}")
        for rel, user in (("ASSIGNED_TO", i.get("assignee")), ("REPORTED_BY", i.get("creator"))):
            handle = people.handle(user)
            if handle:
                link(rel, node, f"Person:{handle}")
        held = i.get("project")
        if held and held.get("slugId"):
            pkey = str(held["slugId"])
            projects.setdefault(pkey, {"key": pkey, "name": str(held.get("name") or pkey)})
            link("IN_PROJECT", node, f"Project:{pkey}")
        c = i.get("cycle")
        if c and c.get("number") is not None:
            ckey = f"{i['team']['key']}-C{int(c['number'])}"
            cycles.setdefault(
                ckey,
                {
                    "key": ckey,
                    "name": str(c.get("name") or f"Cycle {int(c['number'])}"),
                    "starts": c.get("startsAt"),
                    "ends": c.get("endsAt"),
                },
            )
            link("IN_CYCLE", node, f"Cycle:{ckey}")
            link("IN_TEAM", f"Cycle:{ckey}", f"Team:{i['team']['key']}")
        for lab in (i.get("labels") or {}).get("nodes") or []:
            name = str(lab.get("name") or "").strip()
            if name:
                labels.add(name)
                link("LABELED", node, f"Label:{name}")
        if i.get("parent"):
            link("CHILD_OF", node, f"Ticket:{stub(i['parent'])}")
        for rel in (i.get("relations") or {}).get("nodes") or []:
            _relation(rel.get("type"), node, f"Ticket:{stub(rel['relatedIssue'])}", link, skipped)
        for rel in (i.get("inverseRelations") or {}).get("nodes") or []:
            _relation(rel.get("type"), f"Ticket:{stub(rel['issue'])}", node, link, skipped)

    full = {str(i["identifier"]) for i in r.issues}
    for row in tickets.values():
        ws.add("Ticket", {k: v for k, v in row.items() if v is not None})
    for rows, label in ((teams, "Team"), (projects, "Project"), (cycles, "Cycle")):
        for row in rows.values():
            ws.add(label, {k: v for k, v in row.items() if v is not None})
    for name in sorted(labels):
        ws.add("Label", {"name": name})
    for rel in sorted(links):
        pairs = sorted(links[rel])
        if rel == "RELATES_TO":  # one link per pair, whichever side Linear listed it on
            pairs = sorted({tuple(sorted(pair)) for pair in pairs})  # type: ignore[misc]
        for a, b in pairs:
            ws.link(rel, a, b)
    asked = str(r.team["key"])
    fenced = sorted(k for k, t in teams.items() if t["visibility"] != "public" and k != asked)
    return Graph(ws, fenced, len(tickets) - len(full), skipped)


def _relation(
    kind: Any,
    a: str,
    b: str,
    link: Callable[[str, str, str], None],
    skipped: dict[str, int],
) -> None:
    rel = RELATION_LINKS.get(str(kind))
    if rel is None:
        skipped[str(kind)] = skipped.get(str(kind), 0) + 1
    elif a != b:
        link(rel, a, b)


# The scope ----------------------------------------------------------------------------------------------


def _q(text: str) -> str:
    return json.dumps(text, ensure_ascii=False)


def scope_id(team: str) -> str:
    return f"linear-{team.lower()}-{ROLE}"


def scope_toml(team: Mapping[str, Any], fenced: list[str], schema: Schema) -> str:
    """The member grant's scope: everything its team reaches, every team that is not public fenced."""
    if len(fenced) > MAX_START:
        raise BuildError(f"{len(fenced)} teams are not public; a fence starts at most {MAX_START} walks")
    key = str(team["key"])
    lines = [
        f"# The member grant for the Linear team {key}, written by `edgewise world linear {key}`.",
        f"# It reaches what team {key} links to, at most {REGION_DEPTH} steps away, and never enters a",
        "# team that is not public: the exclude takes in each fenced team's issues, cycles and projects.",
        f"# Fenced: {', '.join(fenced) if fenced else 'no team (every other team the key sees is public)'}.",
        "",
        f"id = {_q(scope_id(key))}",
        f"description = {_q(f'Linear team {key}: its issues, projects, cycles and people.')}",
        f"labels = [{', '.join(_q(label) for label in schema.labels)}]",
        "",
        "[relationships]",
        *(f'{rel} = "both"' for rel in schema.relationships),
        "",
        "[region]",
        f"start = [{_q(f'Team:{key}')}]",
        f"depth = {REGION_DEPTH}",
    ]
    if fenced:
        lines += [
            "",
            "[region.exclude]",
            f"start = [{', '.join(_q(f'Team:{k}') for k in fenced)}]",
            "depth = 2",
            "relationships = { " + ", ".join(f'{rel} = "{d}"' for rel, d in FENCE_LINKS.items()) + " }",
        ]
    text = "\n".join(lines) + "\n"
    Scope.from_toml(text)  # a scope that does not load is a bug here, not a file to write
    return text


# The build ----------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Built:
    store: Path
    digest: str
    counts: dict[str, Any]
    region_id: str
    members: int
    kept_out: int
    fenced: list[str]
    seconds: dict[str, float]


def _clear(path: Path) -> None:
    if path.is_dir():
        shutil.rmtree(path)
    elif path.exists():
        path.unlink()


def data_of(ws: Workspace, schema: Schema) -> dict[str, Any]:
    return canonical(ws.nodes, ws.edges, {label: spec.key for label, spec in schema.labels.items()})


def build(
    r: Read,
    wd: WorldDir,
    *,
    schema: Schema | None = None,
    embedder: Embedder | None = None,
    log: Callable[[str], None] | None = None,
) -> Built:
    """Write the store and the member scope with its region, and check the region keeps every fenced team
    out. The store and scope are put in place only when every check passes."""
    say = log or (lambda _msg: None)
    t0 = time.perf_counter()
    schema = schema or Schema.load(SCHEMA_FILE)
    g = graph(r)
    # As the store will hold them (times as UTC datetimes, numbers as their schema type), so the digest of
    # what is written and of what reads back can match.
    g.ws.nodes = {
        label: [schema.coerce_node(label, row) for row in rows] for label, rows in g.ws.nodes.items()
    }
    data = data_of(g.ws, schema)
    digest = graph_digest(data)
    text = scope_toml(r.team, g.fenced, schema)
    wd.root.mkdir(parents=True, exist_ok=True)
    partial = wd.root / "store.partial.rl"
    staged = wd.root / "scopes.partial"
    _clear(partial)
    _clear(staged)
    try:
        sid = hashlib.sha256(f"linear:{r.team['key']}:{digest}".encode()).hexdigest()[:32]
        seconds = write_workspace_checked(
            g.ws, schema, partial, digest, store_id=sid, embedder=embedder, log=say
        )
        staged.mkdir()
        scope_path = staged / wd.scope_file.name
        scope_path.write_text(text, encoding="utf-8")
        t1 = time.perf_counter()
        (added,) = region.add(partial, [scope_path])
        if added.region is None:
            raise BuildError(f"{scope_path.name}: {added.note}")
        scope = Scope.from_toml(text)
        with Store.open(partial) as store:
            members = set(region.members(store, scope.region_id))
            inside = _fenced_items(store, g.fenced)
        seconds["region"] = time.perf_counter() - t1
        leaked = sorted(members & inside)
        if leaked:
            raise BuildError(f"the member region holds {len(leaked)} fenced items, first {leaked[0]}")
        wd.scopes.mkdir(parents=True, exist_ok=True)
        os.replace(scope_path, wd.scope_file)
        os.replace(partial, wd.store)
    finally:
        _clear(partial)
        _clear(staged)
    seconds["total"] = time.perf_counter() - t0
    total = sum(len(rows) for rows in data["nodes"].values())
    counts = {
        "nodes": {label: len(rows) for label, rows in data["nodes"].items()},
        "relationships": {rel: len(pairs) for rel, pairs in data["edges"].items()},
        "total_nodes": total,
        "issues_read": len(r.issues),
        "issues_of_other_teams": g.stubs,
    }
    return Built(wd.store, digest, counts, scope.region_id, len(members), len(inside), g.fenced, seconds)


def _fenced_items(store: Store, fenced: list[str]) -> set[str]:
    """Every node the fence is meant to keep out, found by its own walk: what points into a fenced team
    through IN_TEAM, and the issues of a fenced team's cycles."""
    if not fenced:
        return set()
    rows = idlist.run_chunked(  # one row per piece of the team keys; the union is taken below
        store.run,
        "MATCH (t:Team) WHERE t.key IN $keys "
        "MATCH (n)-[:IN_TEAM]->(t) "
        "OPTIONAL MATCH (m)-[:IN_CYCLE]->(n) "
        "RETURN collect(DISTINCT n._id) + collect(DISTINCT m._id) + collect(DISTINCT t._id) AS ids",
        {},
        "keys",
        fenced,
    )
    return {i for row in rows for i in row["ids"] if i}


def manifest(r: Read, built: Built, *, source: str, seconds: Mapping[str, float]) -> dict[str, Any]:
    return {
        "source": source,
        "team": {"key": r.team["key"], "name": r.team.get("name"), "visibility": r.team.get("visibility")},
        "schema_pin": {
            "repo": q.SDL_REPO,
            "commit": q.SDL_COMMIT,
            "path": q.SDL_PATH,
            "sha256": q.SDL_SHA256,
        },
        "calls": r.calls,
        "cuts": r.cuts,
        "counts": built.counts,
        "graph_digest": built.digest,
        "fenced_teams": built.fenced,
        "region": {"role": ROLE, "id": built.region_id, "members": built.members, "kept_out": built.kept_out},
        "seconds": {k: round(v, 2) for k, v in seconds.items()},
    }
