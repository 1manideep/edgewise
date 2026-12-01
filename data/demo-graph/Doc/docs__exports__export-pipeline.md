---
_id: "Doc:docs/exports/export-pipeline.md"
_label: "Doc"
body: "How an export runs: the web request only creates a job; a worker on the job queue streams rows to a file in storage; the user gets an email with a signed download link that lasts seven days."
path: "docs/exports/export-pipeline.md"
title: "Export pipeline"
---

# docs/exports/export-pipeline.md Export pipeline

How an export runs: the web request only creates a job; a worker on the job queue streams rows to a file in storage; the user gets an email with a signed download link that lasts seven days.

## Links

- IN_PROJECT -> [Project:QRY](../Project/QRY.md)
- REFERENCES -> [Doc:docs/exports/job-queue.md](../Doc/docs__exports__job-queue.md)
- REFERENCES <- [Ticket:QRY-7](../Ticket/QRY-7.md)
