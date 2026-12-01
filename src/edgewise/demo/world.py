"""The made-up workspace's story core: the nodes and edges the public bench questions rest on.

Everything here is invented: the projects, the people (see data/NAMES.md), the tickets and their text.
The generator adds seeded filler around this core; filler never links to a story node, so every bench
question has exactly one right answer.
"""

from __future__ import annotations

from typing import Any

# Plain descriptive names, so nothing here can be mistaken for a real company or product.
PROJECTS: list[dict[str, Any]] = [
    {
        "key": "QRY",
        "name": "Exports and reports",
        "summary": "Exports and scheduled reports: CSV and PDF exports, the report scheduler, and the job "
        "queue that runs them.",
    },
    {
        "key": "LNT",
        "name": "Mobile app",
        "summary": "The mobile app: sign in, push notifications, offline mode and the settings screens.",
    },
    {
        "key": "TLY",
        "name": "Billing",
        "summary": "Billing: invoices, refunds, payment retries, currencies and tax.",
    },
]

HUMANS: list[dict[str, Any]] = [
    {"handle": "orla", "name": "Orla Fenwhistle", "role": "human"},
    {"handle": "dario", "name": "Dario Underhay", "role": "human"},
    {"handle": "sefa", "name": "Sefa Quillfeather", "role": "human"},
    {"handle": "bram", "name": "Bram Kettleby", "role": "human"},
    {"handle": "juno", "name": "Juno Marrowdale", "role": "human"},
    {"handle": "tomas", "name": "Tomas Ashgrove-Lee", "role": "human"},
    {"handle": "priya", "name": "Priya Pennyweather", "role": "human"},
    {"handle": "kit", "name": "Kit Lowmoor", "role": "human"},
]

AGENTS: list[dict[str, Any]] = [
    {"handle": "triage-bot", "name": "Triage Bot", "role": "agent"},
    {"handle": "research-bot", "name": "Research Bot", "role": "agent"},
    {"handle": "docs-bot", "name": "Docs Bot", "role": "agent"},
    {"handle": "release-bot", "name": "Release Bot", "role": "agent"},
]


def _t(
    key: str,
    title: str,
    body: str,
    status: str,
    priority: str,
    created: str,
    updated: str,
    *,
    assignee: str | None,
    reporter: str,
) -> dict[str, Any]:
    return {
        "props": {
            "key": key,
            "title": title,
            "body": body,
            "status": status,
            "priority": priority,
            "created": created,
            "updated": updated,
        },
        "assignee": assignee,
        "reporter": reporter,
    }


TICKETS: list[dict[str, Any]] = [
    # Exports and reports (QRY): the export timeout and the chain that blocks it.
    _t(
        "QRY-3",
        "CSV export times out on large workspaces",
        "Exports over about 50,000 rows stop after 60 seconds with a gateway error. The request handler "
        "builds the whole file in memory before it sends the first byte.",
        "open",
        "high",
        "2026-09-08T09:12:00Z",
        "2026-11-18T16:40:00Z",
        assignee="orla",
        reporter="juno",
    ),
    _t(
        "QRY-7",
        "Move exports to the job queue",
        "Run every export as a background job and email a download link when the file is ready, so no "
        "export depends on the web request staying open.",
        "in progress",
        "high",
        "2026-09-15T10:00:00Z",
        "2026-11-20T11:05:00Z",
        assignee="bram",
        reporter="orla",
    ),
    _t(
        "QRY-9",
        "Job queue drops jobs during deploys",
        "When the workers restart in a deploy, jobs that were running are lost instead of returned to the "
        "queue. Anything long, like an export or an invoice PDF, disappears.",
        "open",
        "highest",
        "2026-09-22T08:30:00Z",
        "2026-11-21T09:45:00Z",
        assignee="kit",
        reporter="release-bot",
    ),
    _t(
        "QRY-12",
        "Large CSV export never finishes",
        "Exporting the full customer list spins for a minute and then fails. Same as the export timeout.",
        "cancelled",
        "medium",
        "2026-10-02T14:20:00Z",
        "2026-10-03T09:00:00Z",
        assignee=None,
        reporter="priya",
    ),
    _t(
        "QRY-15",
        "PDF report fonts look blurry when printed",
        "Charts in the PDF reports use a bitmap font, so printed pages look soft at small sizes.",
        "open",
        "low",
        "2026-10-06T11:00:00Z",
        "2026-11-02T10:10:00Z",
        assignee="tomas",
        reporter="docs-bot",
    ),
    _t(
        "QRY-18",
        "Scheduled reports send twice on the daylight saving change",
        "On the night the clocks went back, every weekly report scheduled for 01:30 was sent twice.",
        "done",
        "high",
        "2026-10-27T07:40:00Z",
        "2026-11-09T15:00:00Z",
        assignee="juno",
        reporter="research-bot",
    ),
    _t(
        "QRY-20",
        "Report scheduler uses local server time",
        "The scheduler compares run times in the server's local time zone, so clock changes shift runs.",
        "done",
        "medium",
        "2026-10-28T09:00:00Z",
        "2026-11-08T17:30:00Z",
        assignee="juno",
        reporter="orla",
    ),
    # Mobile app (LNT): sign in after a reset, offline sync, duplicate pushes, dark mode.
    _t(
        "LNT-4",
        "Sign in fails after a password reset",
        "Users who reset their password see 'session expired' on their first sign in. The app still holds "
        "the old refresh token and tries it before asking for the new password.",
        "in review",
        "highest",
        "2026-09-03T08:00:00Z",
        "2026-11-22T12:15:00Z",
        assignee="sefa",
        reporter="triage-bot",
    ),
    _t(
        "LNT-6",
        "Clear cached tokens when the password changes",
        "Revoke refresh tokens on the server when the password changes, and clear the app's token cache.",
        "done",
        "high",
        "2026-09-10T10:30:00Z",
        "2026-11-19T18:00:00Z",
        assignee="tomas",
        reporter="sefa",
    ),
    _t(
        "LNT-9",
        "Offline mode loses edits made without a connection",
        "Edits made on a train with no signal are gone after the app reconnects, when another device "
        "changed the same note in the meantime.",
        "open",
        "high",
        "2026-09-29T13:00:00Z",
        "2026-11-17T08:20:00Z",
        assignee="juno",
        reporter="kit",
    ),
    _t(
        "LNT-11",
        "Sync conflicts overwrite newer changes",
        "When two devices change the same item, the last device to sync replaces everything, even fields "
        "the other device changed later.",
        "in progress",
        "high",
        "2026-10-01T09:30:00Z",
        "2026-11-20T14:00:00Z",
        assignee="sefa",
        reporter="juno",
    ),
    _t(
        "LNT-14",
        "Push notifications arrive twice on Android",
        "Android phones signed in to two accounts get every push notification twice.",
        "done",
        "medium",
        "2026-10-05T16:00:00Z",
        "2026-11-12T10:00:00Z",
        assignee="tomas",
        reporter="triage-bot",
    ),
    _t(
        "LNT-16",
        "Duplicate push notifications",
        "I get the same notification two times on my phone.",
        "cancelled",
        "low",
        "2026-10-09T19:45:00Z",
        "2026-10-10T08:00:00Z",
        assignee=None,
        reporter="priya",
    ),
    _t(
        "LNT-20",
        "Dark mode for the settings screens",
        "The settings screens ignore the system dark mode and stay bright.",
        "done",
        "low",
        "2026-10-12T10:00:00Z",
        "2026-10-30T16:00:00Z",
        assignee="priya",
        reporter="sefa",
    ),
    # Billing (TLY): refund rounding, double charges, invoice emails, VAT.
    _t(
        "TLY-2",
        "Refunds are rounded to the wrong cent for JPY",
        "A refund of a yen amount comes back with a fractional part and is rounded up, so customers get "
        "one yen too many. Other currencies round down in some cases.",
        "open",
        "high",
        "2026-09-04T09:00:00Z",
        "2026-11-16T10:30:00Z",
        assignee="priya",
        reporter="dario",
    ),
    _t(
        "TLY-5",
        "Store money as integer minor units",
        "Replace floating point amounts with whole numbers of the smallest unit of each currency.",
        "in progress",
        "high",
        "2026-09-11T11:00:00Z",
        "2026-11-21T15:20:00Z",
        assignee="dario",
        reporter="dario",
    ),
    _t(
        "TLY-8",
        "Payment retries charge cards twice",
        "When the payment provider times out, the retry sends a second charge, and some customers are "
        "charged twice for one invoice.",
        "done",
        "highest",
        "2026-09-18T07:15:00Z",
        "2026-11-14T13:00:00Z",
        assignee="bram",
        reporter="research-bot",
    ),
    _t(
        "TLY-10",
        "Invoice emails go out before the PDF is ready",
        "The invoice email links to a PDF that has not been built yet, so the first click shows an error.",
        "open",
        "high",
        "2026-10-07T10:00:00Z",
        "2026-11-19T09:00:00Z",
        assignee="kit",
        reporter="dario",
    ),
    _t(
        "TLY-13",
        "VAT is missing on invoices for EU customers",
        "Invoices for customers in the EU show the net amount only, with no VAT line.",
        "open",
        "medium",
        "2026-10-20T12:00:00Z",
        "2026-11-11T11:00:00Z",
        assignee="juno",
        reporter="docs-bot",
    ),
]

DECISIONS: list[dict[str, Any]] = [
    {
        "props": {
            "id": "D-07",
            "decided_at": "2026-10-14T15:00:00Z",
            "text": "Exports run as background jobs on the job queue, never inside the web request. When "
            "the file is ready, the user gets an email with a download link.",
        },
        "in": "QRY-7",
        "by": "orla",
    },
    {
        "props": {
            "id": "D-12",
            "decided_at": "2026-11-05T11:00:00Z",
            "text": "The report scheduler stores and compares every time in UTC, and converts to the "
            "customer's time zone only for display.",
        },
        "in": "QRY-20",
        "by": "juno",
    },
    {
        "props": {
            "id": "D-15",
            "decided_at": "2026-11-03T10:00:00Z",
            "text": "When a password changes, the server revokes every refresh token for the account, "
            "and the app clears its token cache the next time it starts.",
        },
        "in": "LNT-6",
        "by": "sefa",
    },
    {
        "props": {
            "id": "D-18",
            "decided_at": "2026-11-10T14:30:00Z",
            "text": "When offline edits conflict, the newest change wins field by field, and the app "
            "keeps the other version in the item's history.",
        },
        "in": "LNT-11",
        "by": "sefa",
    },
    {
        "props": {
            "id": "D-19",
            "decided_at": "2026-10-20T09:00:00Z",
            "text": "Android uses one notification channel per account, and the server sends each push "
            "once with a collapse key.",
        },
        "in": "LNT-14",
        "by": "tomas",
    },
    {
        "props": {
            "id": "D-22",
            "decided_at": "2026-10-01T16:00:00Z",
            "text": "Money is stored as whole numbers of each currency's smallest unit, and refunds "
            "round half to even.",
        },
        "in": "TLY-5",
        "by": "dario",
    },
    {
        "props": {
            "id": "D-25",
            "decided_at": "2026-10-08T12:00:00Z",
            "text": "Every charge carries an idempotency key made from the invoice id and the attempt "
            "number, so a retry can never charge twice.",
        },
        "in": "TLY-8",
        "by": "bram",
    },
]

DOCS: list[dict[str, Any]] = [
    {
        "path": "docs/exports/export-pipeline.md",
        "project": "QRY",
        "title": "Export pipeline",
        "body": "How an export runs: the web request only creates a job; a worker on the job queue streams "
        "rows to a file in storage; the user gets an email with a signed download link that lasts "
        "seven days.",
    },
    {
        "path": "docs/exports/job-queue.md",
        "project": "QRY",
        "title": "The job queue",
        "body": "Workers take jobs from the queue with a lease. A job whose worker stops must be returned to "
        "the queue when the lease runs out.",
    },
    {
        "path": "docs/exports/scheduler.md",
        "project": "QRY",
        "title": "Report scheduler",
        "body": "Scheduled reports run from a table of run times. Every time is stored in UTC.",
    },
    {
        "path": "docs/mobile/offline-sync.md",
        "project": "LNT",
        "title": "Offline sync",
        "body": "The app keeps a log of edits made offline and replays them on reconnect. Conflicts are "
        "resolved per field, newest first, and the losing value goes to history.",
    },
    {
        "path": "docs/mobile/sign-in.md",
        "project": "LNT",
        "title": "Sign in and tokens",
        "body": "The app holds a short access token and a long refresh token. A password change revokes "
        "refresh tokens on the server.",
    },
    {
        "path": "docs/billing/payment-retries.md",
        "project": "TLY",
        "title": "Payment retries",
        "body": "A failed charge is retried three times over two days. Each attempt sends an idempotency key "
        "so the provider never charges twice.",
    },
    {
        "path": "docs/billing/money.md",
        "project": "TLY",
        "title": "Money and rounding",
        "body": "All amounts are whole numbers of the currency's minor unit. Yen has no minor unit.",
    },
]

COMMITS: list[dict[str, Any]] = [
    {
        "message": "Stream CSV rows to storage instead of building the file in memory (QRY-3)",
        "at": "2026-11-18T16:30:00Z",
        "fixes": ["QRY-3"],
    },
    {
        "message": "Return running jobs to the queue when a worker stops during a deploy (QRY-9)",
        "at": "2026-11-21T09:40:00Z",
        "fixes": ["QRY-9"],
    },
    {
        "message": "Store and compare scheduler run times in UTC (QRY-20)",
        "at": "2026-11-08T17:20:00Z",
        "fixes": ["QRY-20"],
    },
    {
        "message": "Revoke refresh tokens when the password changes (LNT-6)",
        "at": "2026-11-19T17:50:00Z",
        "fixes": ["LNT-6"],
    },
    {
        "message": "Clear the token cache on the first launch after a reset (LNT-4)",
        "at": "2026-11-22T12:00:00Z",
        "fixes": ["LNT-4"],
    },
    {
        "message": "One notification channel per account on Android (LNT-14)",
        "at": "2026-11-12T09:50:00Z",
        "fixes": ["LNT-14"],
    },
    {
        "message": "Store amounts as integer minor units (TLY-5)",
        "at": "2026-11-21T15:10:00Z",
        "fixes": ["TLY-5"],
    },
    {
        "message": "Send an idempotency key with every payment retry (TLY-8)",
        "at": "2026-11-14T12:45:00Z",
        "fixes": ["TLY-8"],
    },
]

EDGES: dict[str, list[tuple[str, str]]] = {
    "BLOCKS": [
        ("Ticket:QRY-7", "Ticket:QRY-3"),
        ("Ticket:QRY-9", "Ticket:QRY-7"),
        ("Ticket:QRY-9", "Ticket:TLY-10"),
        ("Ticket:TLY-5", "Ticket:TLY-2"),
    ],
    "DUPLICATES": [
        ("Ticket:QRY-12", "Ticket:QRY-3"),
        ("Ticket:LNT-16", "Ticket:LNT-14"),
    ],
    "RELATES_TO": [
        ("Ticket:QRY-18", "Ticket:QRY-20"),
        ("Ticket:LNT-9", "Ticket:LNT-11"),
        ("Ticket:LNT-4", "Ticket:LNT-6"),
    ],
    "REFERENCES": [
        ("Ticket:QRY-7", "Doc:docs/exports/export-pipeline.md"),
        ("Ticket:QRY-9", "Doc:docs/exports/job-queue.md"),
        ("Ticket:QRY-20", "Doc:docs/exports/scheduler.md"),
        ("Ticket:LNT-11", "Doc:docs/mobile/offline-sync.md"),
        ("Ticket:LNT-6", "Doc:docs/mobile/sign-in.md"),
        ("Ticket:TLY-8", "Doc:docs/billing/payment-retries.md"),
        ("Ticket:TLY-5", "Doc:docs/billing/money.md"),
        ("Doc:docs/exports/export-pipeline.md", "Doc:docs/exports/job-queue.md"),
    ],
}

STORY_TICKETS = frozenset(t["props"]["key"] for t in TICKETS)
STORY_DOCS = frozenset(d["path"] for d in DOCS)
