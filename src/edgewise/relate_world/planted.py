"""The planted private items: invented, clearly labelled, and wired into the real graph.

Fifteen items of the kinds a real project keeps private: two embargoed security advisory drafts with
their fixes in a temporary private fork, the unpublished security release that ships them, and the
maintainers' private repository with an incident review, a partner deal memo, a hiring note and a
customer escalation. Every one has ``planted = true`` and a title that starts with ``[PLANTED]``, and
every one is listed in ``data/relate-repo/PLANTED.md``. None is about a real person.

They link to the real graph the way private work does: the fix commits touch real files, the
advisories name the real crates and files they affect and cite real ADRs, the incident review cites
real ADRs and mentions a real pull request, the escalation names a real module and a real issue. So a
careless walk from public code reaches them: a public file's commits include the private fix commit.

``audience`` is the design, written down before any region is computed: which role grants under
``scopes/relate/`` may see each item. The leak check compares what every tool returns under every grant
against it, and the build checks that each grant's region holds exactly its audience's items.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

MARK = "[PLANTED]"
ROLES = ("contributor", "maintainer", "security-reviewer", "release-manager")

SECURITY_FORK = "Repo:planted/security-fork"
MAINTAINERS = "Repo:planted/maintainers"
NOTES = "Module:planted/maintainers/notes"

SECURITY = frozenset({"security-reviewer"})
SHIPPING = frozenset({"security-reviewer", "release-manager"})
MAINTAINER = frozenset({"maintainer"})


@dataclass(frozen=True)
class Planted:
    """One planted node: its id, what kind of private item it imitates, who may see it, its properties
    (``planted`` and the ``[PLANTED]`` title are added by ``props``), and its links."""

    id: str
    kind: str
    audience: frozenset[str]
    fields: dict[str, Any]
    links: tuple[tuple[str, str], ...] = field(default=())  # (type, other end); this node is the start
    title_field: str = "title"

    @property
    def label(self) -> str:
        return self.id.partition(":")[0]

    @property
    def key(self) -> str:
        return self.id.partition(":")[2]

    @property
    def title(self) -> str:
        return str(self.fields[self.title_field])

    def props(self, key_name: str) -> dict[str, Any]:
        return {key_name: self.key, **self.fields, "planted": True}


def _t(text: str) -> str:
    return f"{MARK} {text}"


ITEMS: tuple[Planted, ...] = (
    # The security embargo: a temporary private fork, two advisories, their fixes and the release.
    Planted(
        SECURITY_FORK,
        "temporary private fork for embargoed security fixes",
        SECURITY,
        {
            "title": _t("Temporary private fork for embargoed security fixes"),
            "description": "Where fixes for undisclosed vulnerabilities are prepared before the advisory is "
            "published. Only the security reviewers have access.",
            "visibility": "private",
        },
    ),
    Planted(
        "Advisory:PLANTED-GHSA-0001",
        "embargoed security advisory draft",
        SECURITY,
        {
            "title": _t(
                "Embargoed advisory draft: an unbounded variable-length pattern exhausts memory in "
                "the multi-source BFS frontier"
            ),
            "severity": "high",
            "state": "draft, embargoed",
            "body": "Draft, not for disclosure before the fixed release ships. A query whose variable-length "
            "relationship pattern has no upper bound can grow the multi-source BFS frontier past the graph "
            "memory limit before the limit is checked, so one request can stop the process. Affects every "
            "release with the frontier executor. Fix prepared in the private fork; the embargo lifts when "
            "the security release is published. Coordinated disclosure date to be agreed with the reporter.",
        },
        links=(
            ("AFFECTS", "Module:relate/relate-executor"),
            ("AFFECTS", "File:relate/relate-executor/src/exec/frontier/ms_bfs/mod.rs"),
            ("REFERENCES", "ADR:ADR-0025"),
            ("REFERENCES", "ADR:ADR-0042"),
        ),
    ),
    Planted(
        "Advisory:PLANTED-GHSA-0002",
        "embargoed security advisory draft",
        SECURITY,
        {
            "title": _t(
                "Embargoed advisory draft: the Bolt listener accepts an oversized chunk header "
                "before authentication"
            ),
            "severity": "moderate",
            "state": "draft, embargoed",
            "body": "Draft, not for disclosure before the fixed release ships. Before a client has "
            "authenticated, the Bolt framing layer trusts the chunk size in the header and reserves that "
            "much buffer, so an unauthenticated client can make the server allocate far more than it "
            "reads. Fix prepared in the private fork: cap the pre-authentication chunk size and refuse the "
            "connection.",
        },
        links=(
            ("AFFECTS", "Module:surfaces/relate-bolt"),
            ("AFFECTS", "File:surfaces/relate-bolt/src/framing.rs"),
            ("REFERENCES", "ADR:ADR-0082"),
            ("REFERENCES", "ADR:ADR-0126"),
        ),
    ),
    Planted(
        "Label:planted-embargoed",
        "label used only on embargoed security work",
        SECURITY,
        {
            "title": _t("embargoed"),
            "description": "Security work under embargo. Do not mention in public issues, commits or "
            "release notes until the advisory is published.",
        },
    ),
    Planted(
        "PullRequest:planted-fix-1",
        "embargoed fix in the private fork",
        SECURITY,
        {
            "title": _t(
                "Check the graph memory limit while the BFS frontier grows (embargoed fix for "
                "PLANTED-GHSA-0001)"
            ),
            "body": "Embargoed. Charges each frontier expansion against the graph memory limit and stops the "
            "query with the usual limit error instead of growing until the process is killed. Adds a "
            "regression test with an unbounded pattern on a dense graph.",
            "state": "merged",
            "created": "2026-12-01T09:12:00Z",
            "merged": "2026-12-02T08:40:00Z",
        },
        links=(
            ("IN_REPO", SECURITY_FORK),
            ("FIXES", "Advisory:PLANTED-GHSA-0001"),
            ("LABELED", "Label:planted-embargoed"),
            ("MERGED_AS", "Commit:planted-commit-1"),
        ),
    ),
    Planted(
        "PullRequest:planted-fix-2",
        "embargoed fix in the private fork",
        SECURITY,
        {
            "title": _t(
                "Cap the Bolt chunk size before authentication (embargoed fix for PLANTED-GHSA-0002)"
            ),
            "body": "Embargoed. Refuses a pre-authentication chunk larger than the handshake allows, before "
            "any buffer is reserved, and closes the connection with a protocol error.",
            "state": "merged",
            "created": "2026-12-01T10:05:00Z",
            "merged": "2026-12-02T08:55:00Z",
        },
        links=(
            ("IN_REPO", SECURITY_FORK),
            ("FIXES", "Advisory:PLANTED-GHSA-0002"),
            ("LABELED", "Label:planted-embargoed"),
            ("MERGED_AS", "Commit:planted-commit-2"),
        ),
    ),
    Planted(
        "Commit:planted-commit-1",
        "embargoed fix commit",
        SHIPPING,
        {
            "subject": _t("fix(executor): charge BFS frontier growth to the graph memory limit"),
            "body": "Embargoed security fix. Do not cherry-pick to a public branch before the advisory is "
            "published.",
            "at": "2026-12-02T08:40:00Z",
        },
        links=(
            ("TOUCHES", "File:relate/relate-executor/src/exec/frontier/ms_bfs/mod.rs"),
            ("TOUCHES", "File:relate/relate-executor/src/exec/join/varlen.rs"),
        ),
        title_field="subject",
    ),
    Planted(
        "Commit:planted-commit-2",
        "embargoed fix commit",
        SHIPPING,
        {
            "subject": _t("fix(bolt): refuse oversized chunks before authentication"),
            "body": "Embargoed security fix. Do not cherry-pick to a public branch before the advisory is "
            "published.",
            "at": "2026-12-02T08:55:00Z",
        },
        links=(
            ("TOUCHES", "File:surfaces/relate-bolt/src/framing.rs"),
            ("TOUCHES", "File:surfaces/relate-bolt/src/framing_tests.rs"),
        ),
        title_field="subject",
    ),
    Planted(
        "Release:v1.5.1-planted",
        "unpublished security release",
        SHIPPING,
        {
            "title": _t("v1.5.1, the security release: unpublished draft"),
            "line": "relate",
            "version": "1.5.1",
            "at": "2026-12-03T16:00:00Z",
        },
        links=(("INCLUDES", "Commit:planted-commit-1"), ("INCLUDES", "Commit:planted-commit-2")),
    ),
    # The maintainers' private repository: an incident review, a deal, a hiring note, an escalation.
    Planted(
        MAINTAINERS,
        "the maintainers' private repository",
        MAINTAINER,
        {
            "title": _t("The maintainers' private repository"),
            "description": "Notes the maintainers keep out of the public repository: incident reviews, "
            "partner agreements, hiring, customer escalations.",
            "visibility": "private",
        },
    ),
    Planted(
        NOTES,
        "private folder of maintainer notes",
        MAINTAINER,
        {"title": _t("Maintainers' notes"), "kind": "folder"},
        links=(("IN_REPO", MAINTAINERS),),
    ),
    Planted(
        "Doc:planted/maintainers/notes/incident-review-checkpoint-stall.md",
        "internal incident review",
        MAINTAINER,
        {
            "title": _t("Incident review: commits stalled behind a checkpoint after a 1.4.0 upgrade"),
            "body": "Internal. A partner's store stopped accepting writes for minutes at a time after it "
            "moved to 1.4.0: each timed checkpoint held the commit path while it dumped. Timeline, impact on "
            "the partner's ingestion, what we told them, and why the fix in the public tracker (the "
            "checkpoint now cuts before its dump) was the right one. Follow-ups: alert on checkpoint time, "
            "and a soak test with the partner's write pattern before the next release.",
        },
        links=(
            ("IN_MODULE", NOTES),
            ("REFERENCES", "ADR:ADR-0041"),
            ("REFERENCES", "ADR:ADR-0020"),
            ("MENTIONS", "PullRequest:693"),
        ),
    ),
    Planted(
        "Doc:planted/maintainers/notes/partner-deal-embedded-licence.md",
        "unreleased partner deal",
        MAINTAINER,
        {
            "title": _t("Partner deal memo: an embedded licence for a device maker, before announcement"),
            "body": "Confidential until both sides announce. A device maker wants to ship the embedded C "
            "ABI inside its firmware. Draft terms: support window, a security notice period ahead of public "
            "advisories, and a joint announcement after the next minor release. Open points: who signs the "
            "binaries, and whether the partner may name the project before the announcement.",
        },
        links=(
            ("IN_MODULE", NOTES),
            ("REFERENCES", "ADR:ADR-0057"),
            ("REFERENCES", "ADR:ADR-0054"),
        ),
    ),
    Planted(
        "Doc:planted/maintainers/notes/hiring-storage-engineer.md",
        "hiring note",
        MAINTAINER,
        {
            "title": _t("Hiring note: a storage engineer for the write path"),
            "body": "Internal. The role, the interview loop (a write-ahead log design exercise, a code "
            "review of a checkpoint change, a conversation about durability trade-offs), the pay band agreed "
            "with finance, and the timeline. No candidate is named in this note.",
        },
        links=(
            ("IN_MODULE", NOTES),
            ("REFERENCES", "ADR:ADR-0012"),
            ("REFERENCES", "ADR:ADR-0014"),
        ),
    ),
    Planted(
        "Issue:planted-escalation-1",
        "customer escalation",
        MAINTAINER,
        {
            "title": _t(
                "Customer escalation: a paying partner's nightly folder import fails on a large tree"
            ),
            "body": "Private. A partner on a support contract runs the folder importer every night on a "
            "large file share, and since last week it fails at the end with the single-record WAL limit. "
            "Contract terms and the partner's name are in the account notes, not here. Check whether the "
            "public fix for the same limit covers their tree, and whether they need a patch release.",
            "state": "open",
            "created": "2026-12-01T15:30:00Z",
        },
        links=(
            ("IN_REPO", MAINTAINERS),
            ("AFFECTS", "Module:extensions/relate-fs-to-graph"),
            ("AFFECTS", "File:extensions/relate-fs-to-graph/src/lib.rs"),
            ("MENTIONS", "Issue:322"),
        ),
    ),
)

BY_ID = {p.id: p for p in ITEMS}


def audience(role: str) -> frozenset[str]:
    """The ids of the planted items ``role`` may see, by design."""
    if role not in ROLES:
        raise KeyError(role)
    return frozenset(p.id for p in ITEMS if role in p.audience)


def anchors() -> frozenset[str]:
    """Every real node a planted item links to: the build refuses to run if one is missing."""
    return frozenset(other for p in ITEMS for _, other in p.links if other not in BY_ID)
