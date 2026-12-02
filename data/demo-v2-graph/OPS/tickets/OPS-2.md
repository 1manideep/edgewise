---
_id: "Ticket:OPS-2"
_label: "Ticket"
body: "Found while testing something else. Not urgent, but easy to reproduce."
created: "2026-08-10T15:19:00Z"
key: "OPS-2"
priority: "medium"
status: "in review"
title: "Disk cleanup job fails without a clear error"
updated: "2026-09-08T03:31:00Z"
---

# OPS-2 Disk cleanup job fails without a clear error

Ticket in Platform and deploys (OPS). Status: in review. Priority: medium. Assigned to mila. Reported by release-bot. Created 2026-08-10, updated 2026-09-08.

Found while testing something else. Not urgent, but easy to reproduce.

## Links

- ASSIGNED_TO -> [Person:mila](../../people/mila.md) Mila Grayhaven
- BLOCKS -> [Ticket:OPS-177](OPS-177.md) Build cache drops jobs during restarts
- IN_PROJECT -> [Project:OPS](../README.md) Platform and deploys
- REFERENCES -> [Doc:docs/platform/disk-cleanup-job-debugging.md](../docs/disk-cleanup-job-debugging.md) Debugging the disk cleanup job
- RELATES_TO -> [Ticket:OPS-176](OPS-176.md) Rate limiter fails without a clear error
- REPORTED_BY -> [Person:release-bot](../../people/release-bot.md) Release Bot
- BLOCKS <- [Ticket:OPS-11](OPS-11.md) Build cache fails without a clear error
- DECIDED_IN <- [Decision:D-459](../decisions/D-459.md) For the disk cleanup job, we write a failing test before changing anything.
- FIXES <- [Commit:2599569c7f](../commits/2599569c7f.md) OPS-2: log the disk cleanup job
