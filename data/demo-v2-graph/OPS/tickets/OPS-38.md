---
_id: "Ticket:OPS-38"
_label: "Ticket"
body: "Came up in the weekly review. Nobody owns the job queue right now."
created: "2026-08-07T07:43:00Z"
key: "OPS-38"
priority: "low"
status: "in progress"
title: "Job queue keeps old secrets"
updated: "2026-10-01T14:29:00Z"
---

# OPS-38 Job queue keeps old secrets

Ticket in Platform and deploys (OPS). Status: in progress. Priority: low. Assigned to kit. Reported by dario. Created 2026-08-07, updated 2026-10-01.

Came up in the weekly review. Nobody owns the job queue right now.

## Links

- ASSIGNED_TO -> [Person:kit](../../people/kit.md) Kit Lowmoor
- DUPLICATES -> [Ticket:OPS-88](OPS-88.md) Job queue rolls back too late
- IN_PROJECT -> [Project:OPS](../README.md) Platform and deploys
- REFERENCES -> [Doc:docs/platform/job-queue-debugging.md](../docs/job-queue-debugging.md) Debugging the job queue
- RELATES_TO -> [Ticket:OPS-236](OPS-236.md) Disk cleanup job alerts too often
- RELATES_TO -> [Ticket:OPS-9](OPS-9.md) Job queue drops jobs during restarts
- REPORTED_BY -> [Person:dario](../../people/dario.md) Dario Underhay
- BLOCKS <- [Ticket:OPS-164](OPS-164.md) Build cache is slow for large accounts
- BLOCKS <- [Ticket:OPS-175](OPS-175.md) Log shipping loses logs during a deploy
- DECIDED_IN <- [Decision:D-143](../decisions/D-143.md) For the job queue, we turn it off for the largest accounts until it is fixed.
- FIXES <- [Commit:535984b58c](../commits/535984b58c.md) OPS-38: log the job queue
- RELATES_TO <- [Ticket:OPS-61](OPS-61.md) Job queue fails on a slow network
