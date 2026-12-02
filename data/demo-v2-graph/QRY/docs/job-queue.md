---
_id: "Doc:docs/exports/job-queue.md"
_label: "Doc"
body: "Workers take jobs from the queue with a lease. A job whose worker stops must be returned to the queue when the lease runs out."
path: "docs/exports/job-queue.md"
title: "The job queue"
---

# docs/exports/job-queue.md The job queue

Doc in Exports and reports (QRY), written by kit.

Workers take jobs from the queue with a lease. A job whose worker stops must be returned to the queue when the lease runs out.

## Links

- AUTHORED_BY -> [Person:kit](../../people/kit.md) Kit Lowmoor
- IN_PROJECT -> [Project:QRY](../README.md) Exports and reports
- CITES <- [Decision:D-31](../decisions/D-31.md) Exports over 100,000 rows run on their own worker pool, so they never wait behind billing jobs.
- REFERENCES <- [Doc:docs/exports/export-pipeline.md](export-pipeline.md) Export pipeline
- REFERENCES <- [Ticket:QRY-9](../tickets/QRY-9.md) Job queue drops jobs during deploys
