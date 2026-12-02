---
_id: "Ticket:QRY-45"
_label: "Ticket"
body: "Reported in support twice. Steps: open the job queue, wait a minute, try again."
created: "2026-04-04T05:01:00Z"
key: "QRY-45"
priority: "medium"
status: "in progress"
title: "Job queue is slow for large accounts"
updated: "2026-04-16T20:31:00Z"
---

# QRY-45 Job queue is slow for large accounts

Ticket in Exports and reports (QRY). Status: in progress. Priority: medium. Assigned to tomas. Reported by kit. Created 2026-04-04, updated 2026-04-16.

Reported in support twice. Steps: open the job queue, wait a minute, try again.

## Links

- ASSIGNED_TO -> [Person:tomas](../../people/tomas.md) Tomas Ashgrove-Lee
- BLOCKS -> [Ticket:QRY-112](QRY-112.md) Audit log export ignores the date filter
- BLOCKS -> [Ticket:QRY-51](QRY-51.md) Report chart shows the wrong totals
- IN_PROJECT -> [Project:QRY](../README.md) Exports and reports
- REFERENCES -> [Doc:docs/exports/job-queue-limits.md](../docs/job-queue-limits.md) Job queue limits
- REPORTED_BY -> [Person:kit](../../people/kit.md) Kit Lowmoor
- FIXES <- [Commit:d628e15dc6](../commits/d628e15dc6.md) Add a test for the job queue (QRY-45)
- FIXES <- [Commit:fdca512fd5](../commits/fdca512fd5.md) Speed up the job queue (QRY-45, QRY-78)
