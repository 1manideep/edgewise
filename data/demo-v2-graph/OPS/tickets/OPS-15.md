---
_id: "Ticket:OPS-15"
_label: "Ticket"
body: "Only on the largest accounts. The canary deploy works for everyone else."
created: "2026-06-13T06:35:00Z"
key: "OPS-15"
priority: "medium"
status: "in progress"
title: "Canary deploy drops jobs during restarts"
updated: "2026-07-05T20:18:00Z"
---

# OPS-15 Canary deploy drops jobs during restarts

Ticket in Platform and deploys (OPS). Status: in progress. Priority: medium. Assigned to ezra. Reported by mila. Created 2026-06-13, updated 2026-07-05.

Only on the largest accounts. The canary deploy works for everyone else.

## Links

- ASSIGNED_TO -> [Person:ezra](../../people/ezra.md) Ezra Fenbrook
- BLOCKS -> [Ticket:OPS-85](OPS-85.md) Database backup times out at the end of the month
- IN_PROJECT -> [Project:OPS](../README.md) Platform and deploys
- REPORTED_BY -> [Person:mila](../../people/mila.md) Mila Grayhaven
- BLOCKS <- [Ticket:OPS-158](OPS-158.md) Certificate renewal runs out of disk
- BLOCKS <- [Ticket:OPS-51](OPS-51.md) Log shipping fails on a slow network
- BLOCKS <- [Ticket:OPS-82](OPS-82.md) Rate limiter drops jobs during restarts
- FIXES <- [Commit:283de41ea4](../commits/283de41ea4.md) OPS-15, OPS-31: guard the canary deploy
- FIXES <- [Commit:68b0f83ec7](../commits/68b0f83ec7.md) Guard canary deploy handling (OPS-15)
- FIXES <- [Commit:b85803a9f2](../commits/b85803a9f2.md) Retry the canary deploy (OPS-15)
