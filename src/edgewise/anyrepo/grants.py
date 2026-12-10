"""The role grants of a repository's world, written from the repository's own data.

Three roles (``world.ROLES``), one scope file each in ``DIR/scopes``, its id the role's name:

    maintainer   every node: from the Repo node, every label, every relationship both ways, as deep as
                 the farthest node is. A node no walk from the Repo node reaches (a commit that touched
                 no path, by someone who did nothing else here) starts the walk too.
    contributor  the maintainer's rule, fenced: it never enters a security label or what carries one, an
                 open draft pull request, or an unmerged branch and the commits only that branch holds.
    docs         the documents (Doc and ADR), from the modules that hold them and any docs label, and
                 the commits, pull requests and issues tied to them; the contributor's fence too.

The fence's start nodes, like every rule's, are at most ``scope.MAX_START`` (64). Security labels and
open drafts must all fit; the unmerged branches get the room left, most recently committed first, and a
branch that does not fit is not stored at all (``fence_for``), so no branch is ever outside the fence.

A label is a security label when its name or description (in NFKC form) has a word that starts with
"security" (or "cybersecurity", "appsec..." and the like), "vulnerab", "exploit", "embargo" or "advisory"
(or "advisories"), or that is "sec", "appsec", "infosec", "secops", "vuln", "CVE", "CWE" or "GHSA" (a
plural too), in any case (``SECURITY``). Only the start of a word counts, so "insecure" is not one,
while "securityfix" and "vulnerable" are, and so is a label whose description only mentions security
("not a security issue"):
fencing too much costs a contributor a few public items, fencing too little would hand out embargoed
work. A docs label is one whose name has the word doc, docs or documentation (``DOCS``), and that is not
a security label.

``issue`` then grants each role on the store into the Edgewise home, with ``brief``, as ``edgewise grant
issue --brief`` does.
"""

from __future__ import annotations

import json
import re
import shlex
import shutil
import unicodedata
from collections import deque
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from ..grants import GrantRequest, Home, grants_for_store
from ..relate_world.build import World
from ..relate_world.snapshot import Label
from ..scope import MAX_DEPTH, MAX_START, Scope
from .snapshot import GitHubSnapshot
from .world import ROLES, WorldDir

SECURITY = re.compile(
    r"(?i)(?<![a-z])(?:(?:cyber|app|info|net|web|dev|prod)?security|vulnerab|advisor(?:y|ies)|exploit|embargo"
    r"|(?:(?:app|info|dev|net|web)?sec(?:ops)?|vulns?|cves?|cwes?|ghsa)(?![a-z]))"
)
DOCS = re.compile(r"(?i)(?<![a-z])(?:docs?|documentation)(?![a-z])")
DOCS_DEPTH = 4
FENCE_DEPTH = 1
TTL_SECONDS = 8 * 3600
LIMITS = """[limits]
max_hops_per_session  = 8
max_items_per_session = 25
max_chars_per_session = 12000
max_items_per_call    = 10
"""
# The docs walk, in the order the scope file lists it, with what each step does.
DOCS_STEPS = (
    ("IN_MODULE", "in", "from a module to the documents in it"),
    ("TOUCHES", "in", "from a document to the commits that changed it"),
    ("MERGED_AS", "in", "from such a commit to the pull request merged as it"),
    ("FIXES", "out", "from such a pull request to the issues it fixes"),
    ("REFERENCES", "both", "between documents, and to the issues and pull requests that link a document"),
    ("SUPERSEDES", "both", "between decision records"),
    ("LABELED", "in", "from a docs label to what carries it"),
)
DOCS_LABELS = ("ADR", "Commit", "Doc", "Issue", "Label", "Module", "PullRequest")


class RuleError(ValueError):
    """The repository's data does not fit a rule (too many start nodes, or a walk deeper than allowed)."""


def _plain(text: str) -> str:
    """``text`` in NFKC form, so a full-width or otherwise compatible spelling reads as its plain one."""
    return unicodedata.normalize("NFKC", text)


def is_security(name: str, description: str = "") -> bool:
    return bool(SECURITY.search(_plain(name)) or SECURITY.search(_plain(description)))


def is_docs(name: str, description: str = "") -> bool:
    return bool(DOCS.search(name)) and not is_security(name, description)


# The fence ----------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Fence:
    """What the contributor and docs rules never enter: their exclude's start nodes, by kind, and the
    unmerged branches left out of the store because the start nodes had no room for them."""

    security: tuple[str, ...]
    drafts: tuple[str, ...]
    branches: tuple[str, ...]
    dropped_branches: int = 0

    @property
    def starts(self) -> tuple[str, ...]:
        return (*self.security, *self.drafts, *self.branches)


def fence_for(snap: GitHubSnapshot) -> tuple[Fence, GitHubSnapshot]:
    """The fence of a snapshot, and the snapshot with only the branches the fence has room for (and
    only the commits those branches hold). Fails when the security labels and open drafts alone need
    more than ``MAX_START`` start nodes.

    A label an issue or pull request carries that the label listing lacks (created or renamed between
    the two fetches) is added to the snapshot as a label with no description: otherwise the item's link
    to it would be dropped and a security label it carries would never reach the fence."""
    listed = {lab.name for lab in snap.labels}
    carried = sorted({name for i in snap.items for name in i.labels if name not in listed})
    if carried:
        snap = snap.model_copy(
            update={
                "labels": tuple(
                    sorted((*snap.labels, *(Label(name=n) for n in carried)), key=lambda lab: lab.name)
                )
            }
        )
    security = tuple(
        sorted(f"Label:{lab.name}" for lab in snap.labels if is_security(lab.name, lab.description))
    )
    drafts = tuple(
        f"PullRequest:{i.number}"
        for i in sorted(snap.items, key=lambda i: i.number)
        if i.kind == "pull" and i.state == "open" and i.draft
    )
    room = MAX_START - len(security) - len(drafts)
    if room < 0:
        raise RuleError(
            f"the fence needs {len(security)} security labels and {len(drafts)} open draft pull requests "
            f"as start nodes, {len(security) + len(drafts)} in all, and a rule allows at most {MAX_START}; "
            "the world cannot be fenced as designed"
        )
    recent = sorted(snap.branches, key=lambda b: (b.at, b.name), reverse=True)
    kept = sorted(recent[:room], key=lambda b: b.name)
    held = {sha for b in kept for sha in b.commits}
    trimmed = snap.model_copy(
        update={
            "branches": tuple(kept),
            "branch_commits": tuple(c for c in snap.branch_commits if c.sha in held),
        }
    )
    fence = Fence(
        security=security,
        drafts=drafts,
        branches=tuple(f"Branch:{b.name}" for b in kept),
        dropped_branches=len(recent) - len(kept),
    )
    return fence, trimmed


# Walking the workspace ----------------------------------------------------------------------------------


Steps = Mapping[str, Sequence[str]]


def neighbours(world: World) -> dict[str, list[str]]:
    """Every node's neighbours through any relationship, either way."""
    out: dict[str, list[str]] = {n: [] for n in world.node_ids}
    for pairs in world.workspace.edges.values():
        for a, b in pairs:
            out[a].append(b)
            out[b].append(a)
    return out


def walk(
    steps: Steps, starts: Iterable[str], admit: Callable[[str], bool] = lambda _n: True
) -> dict[str, int]:
    """Breadth first from ``starts`` onto nodes ``admit`` accepts: node to its fewest steps."""
    depth = dict.fromkeys(starts, 0)
    queue = deque(depth)
    while queue:
        here = queue.popleft()
        for there in steps[here]:
            if there not in depth and admit(there):
                depth[there] = depth[here] + 1
                queue.append(there)
    return depth


def fenced(world: World, fence: Fence) -> frozenset[str]:
    """What the fence's exclude reaches (as ``region.excluded`` computes it): its start nodes, and in one
    step against LABELED and ON_BRANCH, what carries a security label and the commits on a branch."""
    starts = set(fence.starts)
    out = set(starts)
    for rel in ("LABELED", "ON_BRANCH"):
        out.update(a for a, b in world.workspace.edges.get(rel, []) if b in starts)
    return frozenset(out)


# The rules ----------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Rule:
    """One role's scope file: its text, and what it was worked out from."""

    role: str
    text: str
    starts: tuple[str, ...]
    depth: int
    notes: tuple[str, ...] = ()

    @property
    def scope(self) -> Scope:
        return Scope.from_toml(self.text)


@dataclass(frozen=True)
class Rules:
    maintainer: Rule
    contributor: Rule
    docs: Rule
    fence: Fence
    docs_labels: tuple[str, ...]
    docs_modules: tuple[str, ...]
    docs_modules_cut: int = 0

    @property
    def by_role(self) -> dict[str, Rule]:
        return {"maintainer": self.maintainer, "contributor": self.contributor, "docs": self.docs}

    def write(self, folder: Path) -> list[Path]:
        """Each role's scope file in ``folder``; returns their paths, in role order."""
        folder.mkdir(parents=True, exist_ok=True)
        out = []
        for role in ROLES:
            path = folder / f"{role}.toml"
            path.write_text(self.by_role[role].text, encoding="utf-8")
            out.append(path)
        return out


def _q(text: str) -> str:
    """A TOML basic string: JSON's escapes are TOML's, and DEL, which TOML forbids raw, is escaped."""
    return json.dumps(text, ensure_ascii=False).replace("\x7f", "\\u007f")


def _starts(entries: Sequence[tuple[str, str]], indent: str = "  ") -> str:
    lines = [f"{indent}{_q(node)},  # {why}" if why else f"{indent}{_q(node)}," for node, why in entries]
    return "[\n" + "\n".join(lines) + "\n]"


def _header(role: str, snap: GitHubSnapshot) -> str:
    src = snap.source
    return (
        f"# {role}.toml for {src.repo} at {src.sha[:12]}: generated by edgewise world github from the\n"
        "# repository's own data (its labels, pull requests, branches, modules and documents). A rebuild\n"
        "# writes it again; nothing in it was invented.\n"
    )


def _fence_entries(fence: Fence) -> list[tuple[str, str]]:
    return [
        *((n, "a security label") for n in fence.security),
        *((n, "an open draft pull request") for n in fence.drafts),
        *((n, "an unmerged branch") for n in fence.branches),
    ]


def _exclude(fence: Fence) -> str:
    if not fence.starts:
        return (
            "# No fence: this repository has no security label, no open draft pull request and no\n"
            "# unmerged branch.\n"
        )
    return (
        f"# Never enter: the {len(fence.security)} security labels (a name or description that says\n"
        "# security, vulnerability, CVE, advisory or GHSA) and every issue and pull request carrying one,\n"
        f"# the {len(fence.drafts)} open draft pull requests, and the {len(fence.branches)} unmerged "
        "branches with the\n# commits only they hold.\n"
        "[region.exclude]\n"
        f"start = {_starts(_fence_entries(fence))}\n"
        f"depth = {FENCE_DEPTH}\n"
        'relationships = { LABELED = "in", ON_BRANCH = "in" }\n'
    )


def _all_both(world: World) -> str:
    return "\n".join(f'{rel} = "both"' for rel in sorted(world.schema.relationships))


def _deepest(steps: Steps, starts: Sequence[str], admit: Callable[[str], bool] = lambda _n: True) -> int:
    reached = walk(steps, starts, admit)
    return max(reached.values(), default=0)


def rules_for(world: World, fence: Fence) -> Rules:
    """The three roles' scope files for this world, each checked to parse as a scope."""
    snap = world.snapshot
    if not isinstance(snap, GitHubSnapshot):
        raise TypeError("rules_for needs a GitHub world")
    repo = f"Repo:{snap.source.repo}"
    steps = neighbours(world)
    labels = sorted(world.schema.labels)
    labels_line = "labels = [" + ", ".join(_q(lab) for lab in labels) + "]\n"

    # Maintainer: the Repo node, and one node of each part of the graph no walk from it reaches.
    starts = [repo]
    reached = set(walk(steps, starts))
    for node in sorted(world.node_ids - reached):
        if node not in reached:
            starts.append(node)
            reached.update(walk(steps, [node]))
    if len(starts) > MAX_START:
        raise RuleError(
            f"{len(starts) - 1} parts of the graph are not linked to the repository, and a rule starts at "
            f"most {MAX_START} walks"
        )
    depth = _deepest(steps, starts)
    if depth > MAX_DEPTH:
        raise RuleError(
            f"the farthest node is {depth} steps from the repository; a rule walks at most {MAX_DEPTH}"
        )
    alone = len(starts) - 1
    start_entries = [(repo, "the repository")] + [(n, "not linked to the repository") for n in starts[1:]]
    maintainer = Rule(
        "maintainer",
        _header("maintainer", snap)
        + 'id = "maintainer"\n'
        + f"description = {_q(f'A maintainer of {snap.source.repo}: every node of its world.')}\n\n"
        + "# Every label of the schema.\n"
        + labels_line
        + "\n# Every relationship, both ways.\n[relationships]\n"
        + _all_both(world)
        + "\n\n"
        + f"# From the repository, {depth} steps deep: the farthest node is {depth} steps away, so the\n"
        + "# region is every node."
        + (f" The {alone} other start nodes are linked to nothing the repository reaches." if alone else "")
        + "\n[region]\n"
        + f"start = {_starts(start_entries)}\n"
        + f"depth = {depth}\n\n"
        + LIMITS,
        tuple(starts),
        depth,
    )

    # Contributor: the same walk, fenced; deep enough for every node the fence leaves reachable.
    walled = fenced(world, fence)
    c_starts = [s for s in starts if s not in walled]
    c_depth = max(depth, _deepest(steps, c_starts, lambda n: n not in walled))
    if c_depth > MAX_DEPTH:
        raise RuleError(
            f"around the fence the farthest node is {c_depth} steps away; a rule walks at most {MAX_DEPTH}"
        )
    c_entries = [e for e in start_entries if e[0] in c_starts]
    contributor = Rule(
        "contributor",
        _header("contributor", snap)
        + 'id = "contributor"\n'
        + "description = "
        + _q(
            f"An outside contributor to {snap.source.repo}: the public work, without security-labelled "
            "issues and pull requests, open draft pull requests and unmerged branches."
        )
        + "\n\n# Every label of the schema.\n"
        + labels_line
        + "\n# Every relationship, both ways.\n[relationships]\n"
        + _all_both(world)
        + "\n\n"
        + f"# The maintainer's walk, {c_depth} steps deep: deep enough for every node the fence leaves\n"
        + "# reachable.\n[region]\n"
        + f"start = {_starts(c_entries)}\n"
        + f"depth = {c_depth}\n\n"
        + _exclude(fence)
        + "\n"
        + LIMITS,
        tuple(c_starts),
        c_depth,
    )

    # Docs: from the modules that hold documents and any docs label.
    docs_labels = tuple(
        sorted(f"Label:{lab.name}" for lab in snap.labels if is_docs(lab.name, lab.description))
    )[:MAX_START]
    held: dict[str, int] = {}
    for a, b in world.workspace.edges.get("IN_MODULE", []):
        if world.schema.label_of(a) in ("Doc", "ADR"):
            held[b] = held.get(b, 0) + 1
    room = MAX_START - len(docs_labels)
    ranked = sorted(held, key=lambda m: (-held[m], m))
    modules = tuple(sorted(ranked[:room]))
    modules_cut = len(ranked) - len(modules)
    d_entries = [
        *((m, f"holds {held[m]} document{'s' if held[m] != 1 else ''}") for m in modules),
        *((lab, "a docs label") for lab in docs_labels),
    ]
    d_labels: tuple[str, ...] = DOCS_LABELS
    d_depth = DOCS_DEPTH
    walk_note = (
        f"# From the modules that hold documents and any docs label, {DOCS_DEPTH} steps deep: a module, its\n"
        "# document, the commit that changed it, the pull request merged as that commit, the issue it fixes."
    )
    if modules_cut:
        walk_note += (
            f"\n# {len(ranked)} modules hold documents and a rule starts at most {MAX_START} walks, so\n"
            f"# these are the {len(modules)} with the most."
        )
    if not d_entries:
        d_entries = [(repo, "the repository: it has no document")]
        d_labels = tuple(sorted((*DOCS_LABELS, "Repo")))
        d_depth = 0
        walk_note = "# This repository has no document and no docs label: the region is the Repo node alone."
    docs = Rule(
        "docs",
        _header("docs", snap)
        + 'id = "docs"\n'
        + "description = "
        + _q(
            f"A documentation writer for {snap.source.repo}: its documents, and the commits, pull requests "
            "and issues tied to them."
        )
        + "\n\n# Documents and decision records, and only what ties work to them. No code file, branch or\n"
        + "# person.\n"
        + "labels = ["
        + ", ".join(_q(lab) for lab in d_labels)
        + "]\n\n[relationships]\n"
        + "\n".join(f'{rel:<10} = "{way}"{" " * (5 - len(way))}  # {why}' for rel, way, why in DOCS_STEPS)
        + "\n\n"
        + walk_note
        + "\n[region]\n"
        + f"start = {_starts(d_entries)}\n"
        + f"depth = {d_depth}\n\n"
        + _exclude(fence)
        + "\n"
        + LIMITS,
        tuple(n for n, _ in d_entries),
        d_depth,
    )
    rules = Rules(
        maintainer=maintainer,
        contributor=contributor,
        docs=docs,
        fence=fence,
        docs_labels=docs_labels,
        docs_modules=modules,
        docs_modules_cut=modules_cut,
    )
    for rule in rules.by_role.values():
        scope = rule.scope  # parses, or fails here rather than in a grant
        if scope.id != rule.role:
            raise RuleError(f"the {rule.role} scope file has the id {scope.id}")
    return rules


# Issuing ------------------------------------------------------------------------------------------------


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9-]+", "-", text.lower()).strip("-")


def agent_name(repo: str, role: str) -> str:
    """The agent that holds ``role`` on this repository's world: ``owner-name-role``, cut to the 41
    characters an agent name may have."""
    stem = _slug(repo.replace("/", "-"))[: 40 - len(role)].strip("-") or "github"
    return f"{stem}-{role}"


@dataclass(frozen=True)
class Issued:
    role: str
    agent: str
    path: Path
    token_id: str
    region_id: str
    expires_at: float


def issue(home: Home, wd: WorldDir, repo: str, *, ttl_seconds: float = TTL_SECONDS) -> list[Issued]:
    """One grant per role on the world's store, with ``brief``, saved under the home. A grant issued
    again for the same agent and scope replaces the earlier one (which is revoked)."""
    wanted = [
        GrantRequest(agent_name(repo, role), wd.scope_file(role), ttl_seconds, brief=True) for role in ROLES
    ]
    grants = grants_for_store(home, wd.store, wanted)
    return [
        Issued(
            role=role,
            agent=g.agent,
            path=home.grant_path(g.agent, g.scope_id, g.store_id),
            token_id=g.token_id,
            region_id=g.region_id,
            expires_at=g.expires_at,
        )
        for role, g in zip(ROLES, grants, strict=True)
    ]


def mcp_line(issued: Issued, store: Path, home: Home) -> str:
    """The ``claude mcp add`` line that serves this grant over stdio, with absolute paths (Claude Code
    starts the server from its own folder)."""
    exe = shutil.which("edgewise") or "edgewise"
    args = [
        "claude", "mcp", "add", f"edgewise-{issued.agent}", "--",
        exe, "serve",
        "--home", str(home.root.resolve()),
        "--store", str(store.resolve()),
        "--grant", str(issued.path.resolve()),
    ]  # fmt: skip
    return shlex.join(args)
