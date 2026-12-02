---
_id: "Ticket:OPS-1"
_label: "Ticket"
body: "Two customers asked about this on the same day. Both use the staging cluster every day."
created: "2026-10-20T00:53:00Z"
key: "OPS-1"
priority: "high"
status: "done"
title: "Staging cluster uses the wrong time zone"
updated: "2026-10-25T20:04:00Z"
---

# OPS-1 Staging cluster uses the wrong time zone

Ticket in Platform and deploys (OPS). Status: done. Priority: high. Assigned to release-bot. Reported by omar. Created 2026-10-20, updated 2026-10-25.

Two customers asked about this on the same day. Both use the staging cluster every day.

## Links

- ASSIGNED_TO -> [Person:release-bot](../../people/release-bot.md) Release Bot
- BLOCKS -> [Ticket:OPS-181](OPS-181.md) Status page skips the health check
- BLOCKS -> [Ticket:OPS-21](OPS-21.md) Log shipping skips the health check
- IN_PROJECT -> [Project:OPS](../README.md) Platform and deploys
- REPORTED_BY -> [Person:omar](../../people/omar.md) Omar Tidewell
- BLOCKS <- [Ticket:OPS-185](OPS-185.md) Job queue is slow for large accounts
- BLOCKS <- [Ticket:OPS-191](OPS-191.md) Job queue runs out of disk
- DECIDED_IN <- [Decision:D-520](../decisions/D-520.md) For the staging cluster, we add an alert before changing anything.
- FIXES <- [Commit:0db1abcbb8](../commits/0db1abcbb8.md) Simplify staging cluster handling (OPS-1)
