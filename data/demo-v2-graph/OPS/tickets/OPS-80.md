---
_id: "Ticket:OPS-80"
_label: "Ticket"
body: "Seen by 27 customers this week. It started after the last release."
created: "2026-06-14T12:27:00Z"
key: "OPS-80"
priority: "medium"
status: "done"
title: "Database backup fails without a clear error"
updated: "2026-06-30T21:24:00Z"
---

# OPS-80 Database backup fails without a clear error

Ticket in Platform and deploys (OPS). Status: done. Priority: medium. Not assigned. Reported by release-bot. Created 2026-06-14, updated 2026-06-30.

Seen by 27 customers this week. It started after the last release.

## Links

- IN_PROJECT -> [Project:OPS](../README.md) Platform and deploys
- REPORTED_BY -> [Person:release-bot](../../people/release-bot.md) Release Bot
- BLOCKS <- [Ticket:OPS-124](OPS-124.md) Alert rule fails without a clear error
- BLOCKS <- [Ticket:OPS-185](OPS-185.md) Job queue is slow for large accounts
- DECIDED_IN <- [Decision:D-352](../decisions/D-352.md) For the database backup, we remove the option instead of fixing it.
- FIXES <- [Commit:2ae50cc13b](../commits/2ae50cc13b.md) OPS-80: retry the database backup
- RELATES_TO <- [Ticket:OPS-54](OPS-54.md) Rate limiter keeps old secrets
