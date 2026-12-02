---
_id: "Ticket:OPS-74"
_label: "Ticket"
body: "The fix looks small, but the disk cleanup job has no tests yet."
created: "2026-04-19T01:15:00Z"
key: "OPS-74"
priority: "high"
status: "done"
title: "Disk cleanup job drops jobs during restarts"
updated: "2026-05-10T04:01:00Z"
---

# OPS-74 Disk cleanup job drops jobs during restarts

Ticket in Platform and deploys (OPS). Status: done. Priority: high. Assigned to ezra. Reported by ezra. Created 2026-04-19, updated 2026-05-10.

The fix looks small, but the disk cleanup job has no tests yet.

## Links

- ASSIGNED_TO -> [Person:ezra](../../people/ezra.md) Ezra Fenbrook
- BLOCKS -> [Ticket:OPS-210](OPS-210.md) Certificate renewal pages the wrong team
- BLOCKS -> [Ticket:OPS-211](OPS-211.md) Canary deploy is slow for large accounts
- BLOCKS -> [Ticket:OPS-231](OPS-231.md) Staging cluster alerts too often
- IN_PROJECT -> [Project:OPS](../README.md) Platform and deploys
- RELATES_TO -> [Ticket:OPS-63](OPS-63.md) Certificate renewal uses the wrong time zone
- RELATES_TO -> [Ticket:SRH-183](../../SRH/tickets/SRH-183.md) Search bar ignores quoted phrases
- REPORTED_BY -> [Person:ezra](../../people/ezra.md) Ezra Fenbrook
- DECIDED_IN <- [Decision:D-513](../decisions/D-513.md) For the disk cleanup job, we move it to the shared library.
- FIXES <- [Commit:0b1f0b8c25](../commits/0b1f0b8c25.md) Add a test for the disk cleanup job (OPS-74)
