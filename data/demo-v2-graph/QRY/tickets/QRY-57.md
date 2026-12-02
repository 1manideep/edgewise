---
_id: "Ticket:QRY-57"
_label: "Ticket"
body: "Support has a workaround, but it takes them ten minutes each time."
created: "2026-09-21T08:23:00Z"
key: "QRY-57"
priority: "highest"
status: "done"
title: "Export worker cuts off long names"
updated: "2026-10-14T08:32:00Z"
---

# QRY-57 Export worker cuts off long names

Ticket in Exports and reports (QRY). Status: done. Priority: highest. Assigned to bram. Reported by release-bot. Created 2026-09-21, updated 2026-10-14.

Support has a workaround, but it takes them ten minutes each time.

## Links

- ASSIGNED_TO -> [Person:bram](../../people/bram.md) Bram Kettleby
- IN_PROJECT -> [Project:QRY](../README.md) Exports and reports
- REFERENCES -> [Doc:docs/exports/export-worker-faq.md](../docs/export-worker-faq.md) Export worker questions
- RELATES_TO -> [Ticket:QRY-71](QRY-71.md) CSV export uses the wrong time zone
- REPORTED_BY -> [Person:release-bot](../../people/release-bot.md) Release Bot
- BLOCKS <- [Ticket:QRY-153](QRY-153.md) Warehouse sync shows stale data
- BLOCKS <- [Ticket:QRY-158](QRY-158.md) Export email cuts off long names
- DECIDED_IN <- [Decision:D-426](../decisions/D-426.md) For the export worker, we move it to the shared library.
- FIXES <- [Commit:4e71c32ae5](../commits/4e71c32ae5.md) QRY-57: log the export worker
- FIXES <- [Commit:c0ca5c929b](../commits/c0ca5c929b.md) Retry export worker handling (QRY-57)
- FIXES <- [Commit:d58d7a6582](../commits/d58d7a6582.md) Refactor export worker handling (QRY-57)
- RELATES_TO <- [Ticket:QRY-211](QRY-211.md) Download link is slow for large accounts
