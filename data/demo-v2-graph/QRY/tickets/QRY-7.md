---
_id: "Ticket:QRY-7"
_label: "Ticket"
body: "Run every export as a background job and email a download link when the file is ready, so no export depends on the web request staying open."
created: "2026-09-15T10:00:00Z"
key: "QRY-7"
priority: "high"
status: "in progress"
title: "Move exports to the job queue"
updated: "2026-11-20T11:05:00Z"
---

# QRY-7 Move exports to the job queue

Ticket in Exports and reports (QRY). Status: in progress. Priority: high. Assigned to bram. Reported by orla. Created 2026-09-15, updated 2026-11-20.

Run every export as a background job and email a download link when the file is ready, so no export depends on the web request staying open.

## Links

- ASSIGNED_TO -> [Person:bram](../../people/bram.md) Bram Kettleby
- BLOCKS -> [Ticket:QRY-3](QRY-3.md) CSV export times out on large workspaces
- IN_PROJECT -> [Project:QRY](../README.md) Exports and reports
- REFERENCES -> [Doc:docs/exports/export-pipeline.md](../docs/export-pipeline.md) Export pipeline
- REPORTED_BY -> [Person:orla](../../people/orla.md) Orla Fenwhistle
- BLOCKS <- [Ticket:QRY-9](QRY-9.md) Job queue drops jobs during deploys
- DECIDED_IN <- [Decision:D-07](../decisions/D-07.md) Exports run as background jobs on the job queue, never inside the web request.
- RELATES_TO <- [Ticket:QRY-22](QRY-22.md) Give large exports their own worker pool
