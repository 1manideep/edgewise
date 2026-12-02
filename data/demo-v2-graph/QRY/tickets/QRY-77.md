---
_id: "Ticket:QRY-77"
_label: "Ticket"
body: "Support has a workaround, but it takes them ten minutes each time."
created: "2026-11-09T19:07:00Z"
key: "QRY-77"
priority: "medium"
status: "in review"
title: "Report chart is slow for large accounts"
updated: "2026-11-30T00:38:00Z"
---

# QRY-77 Report chart is slow for large accounts

Ticket in Exports and reports (QRY). Status: in review. Priority: medium. Assigned to juno. Reported by silas. Created 2026-11-09, updated 2026-11-30.

Support has a workaround, but it takes them ten minutes each time.

## Links

- ASSIGNED_TO -> [Person:juno](../../people/juno.md) Juno Marrowdale
- IN_PROJECT -> [Project:QRY](../README.md) Exports and reports
- REFERENCES -> [Doc:docs/exports/report-chart-debugging.md](../docs/report-chart-debugging.md) Debugging the report chart
- RELATES_TO -> [Ticket:QRY-72](QRY-72.md) Shared report link fails on a slow network
- REPORTED_BY -> [Person:silas](../../people/silas.md) Silas Merriwick
- BLOCKS <- [Ticket:QRY-125](QRY-125.md) Job queue shows stale data
- BLOCKS <- [Ticket:QRY-219](QRY-219.md) Audit log export times out at the end of the month
- DECIDED_IN <- [Decision:D-541](../decisions/D-541.md) For the report chart, we turn it off for the largest accounts until it is fixed.
- FIXES <- [Commit:edf783d914](../commits/edf783d914.md) Clean up report chart handling (QRY-77, QRY-228)
- RELATES_TO <- [Ticket:QRY-214](QRY-214.md) Report scheduler loses the column order
