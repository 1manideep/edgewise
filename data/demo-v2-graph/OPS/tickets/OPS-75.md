---
_id: "Ticket:OPS-75"
_label: "Ticket"
body: "Only on the largest accounts. The certificate renewal works for everyone else."
created: "2026-03-17T01:46:00Z"
key: "OPS-75"
priority: "lowest"
status: "done"
title: "Certificate renewal starts before the database is ready"
updated: "2026-04-24T12:17:00Z"
---

# OPS-75 Certificate renewal starts before the database is ready

Ticket in Platform and deploys (OPS). Status: done. Priority: lowest. Not assigned. Reported by kit. Created 2026-03-17, updated 2026-04-24.

Only on the largest accounts. The certificate renewal works for everyone else.

## Links

- BLOCKS -> [Ticket:OPS-43](OPS-43.md) Database backup runs out of disk
- IN_PROJECT -> [Project:OPS](../README.md) Platform and deploys
- RELATES_TO -> [Ticket:OPS-92](OPS-92.md) Log shipping is slow for large accounts
- REPORTED_BY -> [Person:kit](../../people/kit.md) Kit Lowmoor
- BLOCKS <- [Ticket:OPS-118](OPS-118.md) Staging cluster times out at the end of the month
- BLOCKS <- [Ticket:OPS-185](OPS-185.md) Job queue is slow for large accounts
- DECIDED_IN <- [Decision:D-138](../decisions/D-138.md) For the certificate renewal, we put the change behind a feature flag first.
- DECIDED_IN <- [Decision:D-184](../decisions/D-184.md) For the certificate renewal, we put the change behind a feature flag first.
- FIXES <- [Commit:742d2c356d](../commits/742d2c356d.md) Refactor the certificate renewal (OPS-75)
