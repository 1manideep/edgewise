---
_id: "Ticket:QRY-20"
_label: "Ticket"
body: "The scheduler compares run times in the server's local time zone, so clock changes shift runs."
created: "2026-10-28T09:00:00Z"
key: "QRY-20"
priority: "medium"
status: "done"
title: "Report scheduler uses local server time"
updated: "2026-11-08T17:30:00Z"
---

# QRY-20 Report scheduler uses local server time

Ticket in Exports and reports (QRY). Status: done. Priority: medium. Assigned to juno. Reported by orla. Created 2026-10-28, updated 2026-11-08.

The scheduler compares run times in the server's local time zone, so clock changes shift runs.

## Links

- ASSIGNED_TO -> [Person:juno](../../people/juno.md) Juno Marrowdale
- IN_PROJECT -> [Project:QRY](../README.md) Exports and reports
- REFERENCES -> [Doc:docs/exports/scheduler.md](../docs/scheduler.md) Report scheduler
- REPORTED_BY -> [Person:orla](../../people/orla.md) Orla Fenwhistle
- DECIDED_IN <- [Decision:D-12](../decisions/D-12.md) The report scheduler stores and compares every time in UTC, and converts to the customer's time...
- FIXES <- [Commit:dd646d2d96](../commits/dd646d2d96.md) Store and compare scheduler run times in UTC (QRY-20)
- RELATES_TO <- [Ticket:QRY-18](QRY-18.md) Scheduled reports send twice on the daylight saving change
