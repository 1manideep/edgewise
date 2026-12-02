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

Ticket in Exports and reports (QRY). Status: open. Priority: highest. Assigned to kit. Reported by release-bot. Created 2026-09-22, updated 2026-11-21.

When the workers restart in a deploy, jobs that were running are lost instead of returned to the queue. Anything long, like an export or an invoice PDF, disappears.

## Links

- ASSIGNED_TO -> [Person:kit](../../people/kit.md) Kit Lowmoor
- BLOCKS -> [Ticket:QRY-22](QRY-22.md) Give large exports their own worker pool
- BLOCKS -> [Ticket:QRY-7](QRY-7.md) Move exports to the job queue
- BLOCKS -> [Ticket:TLY-10](../../TLY/tickets/TLY-10.md) Invoice emails go out before the PDF is ready
- IN_PROJECT -> [Project:QRY](../README.md) Exports and reports
- REFERENCES -> [Doc:docs/exports/job-queue.md](../docs/job-queue.md) The job queue
- REFERENCES -> [Doc:docs/leadership/hosting-contract.md](../../LDR/docs/hosting-contract.md) (private) Hosting contract (plan Quillon)
- REPORTED_BY -> [Person:release-bot](../../people/release-bot.md) Release Bot
- FIXES <- [Commit:ddb4789b1c](../commits/ddb4789b1c.md) Return running jobs to the queue when a worker stops during a deploy (QRY-9)
