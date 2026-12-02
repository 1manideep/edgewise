---
_id: "Ticket:QRY-75"
_label: "Ticket"
body: "Happens only for some accounts. Logs show nothing unusual around the export worker."
created: "2026-10-12T00:58:00Z"
key: "QRY-75"
priority: "high"
status: "backlog"
title: "Export worker runs after the account is closed"
updated: "2026-11-03T10:03:00Z"
---

# QRY-75 Export worker runs after the account is closed

Ticket in Exports and reports (QRY). Status: backlog. Priority: high. Assigned to orla. Reported by research-bot. Created 2026-10-12, updated 2026-11-03.

Happens only for some accounts. Logs show nothing unusual around the export worker.

## Links

- ASSIGNED_TO -> [Person:orla](../../people/orla.md) Orla Fenwhistle
- BLOCKS -> [Ticket:QRY-137](QRY-137.md) Report chart misses the last row
- BLOCKS -> [Ticket:QRY-223](QRY-223.md) Shared report link times out at the end of the month
- IN_PROJECT -> [Project:QRY](../README.md) Exports and reports
- REFERENCES -> [Doc:docs/platform/worker-pool-overview.md](../../OPS/docs/worker-pool-overview.md) How the worker pool works
- REPORTED_BY -> [Person:research-bot](../../people/research-bot.md) Research Bot
- DECIDED_IN <- [Decision:D-496](../decisions/D-496.md) For the export worker, we roll it out to ten percent of accounts first.
- FIXES <- [Commit:d00b898a84](../commits/d00b898a84.md) Add a test for the export worker (QRY-75, QRY-176)
