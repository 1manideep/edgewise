---
_id: "Doc:docs/exports/export-pipeline.md"
_label: "Doc"
body: "How an export runs: the web request only creates a job; a worker on the job queue streams rows to a file in storage; the user gets an email with a signed download link that lasts seven days."
path: "docs/exports/export-pipeline.md"
title: "Export pipeline"
---

# docs/exports/export-pipeline.md Export pipeline

Doc in Exports and reports (QRY), written by bram.

How an export runs: the web request only creates a job; a worker on the job queue streams rows to a file in storage; the user gets an email with a signed download link that lasts seven days.

## Links

- AUTHORED_BY -> [Person:bram](../../people/bram.md) Bram Kettleby
- IN_PROJECT -> [Project:QRY](../README.md) Exports and reports
- REFERENCES -> [Doc:docs/exports/job-queue.md](job-queue.md) The job queue
- REFERENCES <- [Ticket:QRY-7](../tickets/QRY-7.md) Move exports to the job queue
