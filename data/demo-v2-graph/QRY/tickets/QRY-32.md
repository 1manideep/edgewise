---
_id: "Ticket:QRY-32"
_label: "Ticket"
body: "Only on the largest accounts. The CSV export works for everyone else."
created: "2026-03-20T15:35:00Z"
key: "QRY-32"
priority: "high"
status: "done"
title: "CSV export breaks on empty results"
updated: "2026-05-04T10:32:00Z"
---

# QRY-32 CSV export breaks on empty results

Ticket in Exports and reports (QRY). Status: done. Priority: high. Assigned to bram. Reported by tomas. Created 2026-03-20, updated 2026-05-04.

Only on the largest accounts. The CSV export works for everyone else.

## Links

- ASSIGNED_TO -> [Person:bram](../../people/bram.md) Bram Kettleby
- BLOCKS -> [Ticket:QRY-231](QRY-231.md) Shared report link is slow for large accounts
- IN_PROJECT -> [Project:QRY](../README.md) Exports and reports
- REFERENCES -> [Doc:docs/exports/csv-export-limits.md](../docs/csv-export-limits.md) CSV export limits
- REPORTED_BY -> [Person:tomas](../../people/tomas.md) Tomas Ashgrove-Lee
- BLOCKS <- [Ticket:QRY-82](QRY-82.md) Usage report runs after the account is closed
- DUPLICATES <- [Ticket:QRY-41](QRY-41.md) CSV export goes to the wrong address
- FIXES <- [Commit:08216f710d](../commits/08216f710d.md) Handle the CSV export (QRY-32)
- FIXES <- [Commit:240ce1a852](../commits/240ce1a852.md) Simplify the CSV export (QRY-32)
- FIXES <- [Commit:4f1323bced](../commits/4f1323bced.md) Guard CSV export handling (QRY-32)
