---
_id: "Ticket:OPS-9"
_label: "Ticket"
body: "Found while testing something else. Not urgent, but easy to reproduce."
created: "2026-05-24T17:38:00Z"
key: "OPS-9"
priority: "lowest"
status: "done"
title: "Job queue drops jobs during restarts"
updated: "2026-06-19T12:33:00Z"
---

# OPS-9 Job queue drops jobs during restarts

Ticket in Platform and deploys (OPS). Status: done. Priority: lowest. Not assigned. Reported by ezra. Created 2026-05-24, updated 2026-06-19.

Found while testing something else. Not urgent, but easy to reproduce.

## Links

- BLOCKS -> [Ticket:OPS-202](OPS-202.md) Database backup fails on a slow network
- IN_PROJECT -> [Project:OPS](../README.md) Platform and deploys
- REFERENCES -> [Doc:docs/platform/job-queue-limits.md](../docs/job-queue-limits.md) Job queue limits
- RELATES_TO -> [Ticket:OPS-106](OPS-106.md) Disk cleanup job breaks on empty results
- REPORTED_BY -> [Person:ezra](../../people/ezra.md) Ezra Fenbrook
- BLOCKS <- [Ticket:OPS-23](OPS-23.md) Disk cleanup job is slow for large accounts
- BLOCKS <- [Ticket:OPS-78](OPS-78.md) Log shipping shows stale data
- DECIDED_IN <- [Decision:D-137](../decisions/D-137.md) For the job queue, we write a failing test before changing anything.
- DECIDED_IN <- [Decision:D-292](../decisions/D-292.md) For the job queue, we remove the option instead of fixing it.
- FIXES <- [Commit:99beaa8329](../commits/99beaa8329.md) Add a test for the job queue (OPS-9, OPS-104)
- RELATES_TO <- [Ticket:OPS-38](OPS-38.md) Job queue keeps old secrets
