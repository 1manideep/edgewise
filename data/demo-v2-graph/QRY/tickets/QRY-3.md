---
_id: "Ticket:QRY-3"
_label: "Ticket"
body: "Exports over about 50,000 rows stop after 60 seconds with a gateway error. The request handler builds the whole file in memory before it sends the first byte."
created: "2026-09-08T09:12:00Z"
key: "QRY-3"
priority: "high"
status: "open"
title: "CSV export times out on large workspaces"
updated: "2026-11-18T16:40:00Z"
---

# QRY-3 CSV export times out on large workspaces

Ticket in Exports and reports (QRY). Status: open. Priority: high. Assigned to orla. Reported by juno. Created 2026-09-08, updated 2026-11-18.

Exports over about 50,000 rows stop after 60 seconds with a gateway error. The request handler builds the whole file in memory before it sends the first byte.

## Links

- ASSIGNED_TO -> [Person:orla](../../people/orla.md) Orla Fenwhistle
- IN_PROJECT -> [Project:QRY](../README.md) Exports and reports
- REPORTED_BY -> [Person:juno](../../people/juno.md) Juno Marrowdale
- BLOCKS <- [Ticket:QRY-7](QRY-7.md) Move exports to the job queue
- DUPLICATES <- [Ticket:QRY-12](QRY-12.md) Large CSV export never finishes
- FIXES <- [Commit:4c13e30d60](../commits/4c13e30d60.md) Stream CSV rows to storage instead of building the file in memory (QRY-3)
