---
_id: "Ticket:QRY-9"
_label: "Ticket"
body: "When the workers restart in a deploy, jobs that were running are lost instead of returned to the queue. Anything long, like an export or an invoice PDF, disappears."
created: "2026-09-22T08:30:00Z"
key: "QRY-9"
priority: "highest"
status: "open"
title: "Job queue drops jobs during deploys"
updated: "2026-11-21T09:45:00Z"
---

# QRY-9 Job queue drops jobs during deploys

When the workers restart in a deploy, jobs that were running are lost instead of returned to the queue. Anything long, like an export or an invoice PDF, disappears.

## Links

- ASSIGNED_TO -> [Person:kit](../Person/kit.md)
- BLOCKS -> [Ticket:QRY-7](../Ticket/QRY-7.md)
- BLOCKS -> [Ticket:TLY-10](../Ticket/TLY-10.md)
- IN_PROJECT -> [Project:QRY](../Project/QRY.md)
- REFERENCES -> [Doc:docs/exports/job-queue.md](../Doc/docs__exports__job-queue.md)
- REPORTED_BY -> [Person:release-bot](../Person/release-bot.md)
- FIXES <- [Commit:ddb4789b1c](../Commit/ddb4789b1c.md)
