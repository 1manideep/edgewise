---
_id: "Ticket:QRY-64"
_label: "Ticket"
body: "Happens only for some accounts. Logs show nothing unusual around the download link."
created: "2026-07-27T15:02:00Z"
key: "QRY-64"
priority: "medium"
status: "in progress"
title: "Download link shows the wrong totals"
updated: "2026-08-20T19:13:00Z"
---

# QRY-64 Download link shows the wrong totals

Ticket in Exports and reports (QRY). Status: in progress. Priority: medium. Assigned to kit. Reported by priya. Created 2026-07-27, updated 2026-08-20.

Happens only for some accounts. Logs show nothing unusual around the download link.

## Links

- ASSIGNED_TO -> [Person:kit](../../people/kit.md) Kit Lowmoor
- IN_PROJECT -> [Project:QRY](../README.md) Exports and reports
- RELATES_TO -> [Ticket:QRY-222](QRY-222.md) Report filter runs after the account is closed
- REPORTED_BY -> [Person:priya](../../people/priya.md) Priya Pennyweather
- BLOCKS <- [Ticket:QRY-41](QRY-41.md) CSV export goes to the wrong address
- BLOCKS <- [Ticket:QRY-97](QRY-97.md) Shared report link cuts off long names
- DECIDED_IN <- [Decision:D-330](../decisions/D-330.md) For the download link, we write a failing test before changing anything.
- FIXES <- [Commit:2b1ffd29ea](../commits/2b1ffd29ea.md) Handle the download link (QRY-64, QRY-35)
