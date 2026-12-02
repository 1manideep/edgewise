---
_id: "Ticket:QRY-22"
_label: "Ticket"
body: "Exports over 100,000 rows still wait behind invoice PDFs on the shared workers. Follow-up to moving exports to the job queue."
created: "2026-11-02T10:15:00Z"
key: "QRY-22"
priority: "high"
status: "in progress"
title: "Give large exports their own worker pool"
updated: "2026-11-24T15:30:00Z"
---

# QRY-22 Give large exports their own worker pool

Ticket in Exports and reports (QRY). Status: in progress. Priority: high. Assigned to bram. Reported by orla. Created 2026-11-02, updated 2026-11-24.

Exports over 100,000 rows still wait behind invoice PDFs on the shared workers. Follow-up to moving exports to the job queue.

## Links

- ASSIGNED_TO -> [Person:bram](../../people/bram.md) Bram Kettleby
- IN_PROJECT -> [Project:QRY](../README.md) Exports and reports
- RELATES_TO -> [Ticket:QRY-7](QRY-7.md) Move exports to the job queue
- REPORTED_BY -> [Person:orla](../../people/orla.md) Orla Fenwhistle
- BLOCKS <- [Ticket:LDR-4](../../LDR/tickets/LDR-4.md) (private) Approve plan Tamberlyn: a second worker pool for exports
- BLOCKS <- [Ticket:QRY-9](QRY-9.md) Job queue drops jobs during deploys
- DECIDED_IN <- [Decision:D-31](../decisions/D-31.md) Exports over 100,000 rows run on their own worker pool, so they never wait behind billing jobs.
