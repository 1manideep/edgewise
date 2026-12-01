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

Exports over about 50,000 rows stop after 60 seconds with a gateway error. The request handler builds the whole file in memory before it sends the first byte.

## Links

- ASSIGNED_TO -> [Person:orla](../Person/orla.md)
- IN_PROJECT -> [Project:QRY](../Project/QRY.md)
- REPORTED_BY -> [Person:juno](../Person/juno.md)
- BLOCKS <- [Ticket:QRY-7](../Ticket/QRY-7.md)
- DUPLICATES <- [Ticket:QRY-12](../Ticket/QRY-12.md)
- FIXES <- [Commit:4c13e30d60](../Commit/4c13e30d60.md)
