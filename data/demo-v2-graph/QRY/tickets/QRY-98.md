---
_id: "Ticket:QRY-98"
_label: "Ticket"
body: "Only on the largest accounts. The warehouse sync works for everyone else."
created: "2026-04-21T04:22:00Z"
key: "QRY-98"
priority: "medium"
status: "in progress"
title: "Warehouse sync misses the last row"
updated: "2026-06-01T12:21:00Z"
---

# QRY-98 Warehouse sync misses the last row

Ticket in Exports and reports (QRY). Status: in progress. Priority: medium. Assigned to release-bot. Reported by bram. Created 2026-04-21, updated 2026-06-01.

Only on the largest accounts. The warehouse sync works for everyone else.

## Links

- ASSIGNED_TO -> [Person:release-bot](../../people/release-bot.md) Release Bot
- BLOCKS -> [Ticket:QRY-150](QRY-150.md) Report scheduler has no progress indicator
- IN_PROJECT -> [Project:QRY](../README.md) Exports and reports
- REFERENCES -> [Doc:docs/exports/audit-log-export-runbook.md](../docs/audit-log-export-runbook.md) Audit log export runbook
- REPORTED_BY -> [Person:bram](../../people/bram.md) Bram Kettleby
- BLOCKS <- [Ticket:LDR-9](../../LDR/tickets/LDR-9.md) (private) Budget sign-off for the warehouse sync work in Exports and reports (plan Vessaro)
- FIXES <- [Commit:1495143df0](../commits/1495143df0.md) Clean up warehouse sync handling (QRY-153, QRY-98)
- FIXES <- [Commit:a3b052907f](../commits/a3b052907f.md) QRY-98: retry the warehouse sync
