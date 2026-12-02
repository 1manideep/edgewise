---
_id: "Ticket:OPS-18"
_label: "Ticket"
body: "Only on the largest accounts. The secrets store works for everyone else."
created: "2026-05-30T07:47:00Z"
key: "OPS-18"
priority: "highest"
status: "done"
title: "Secrets store uses the wrong time zone"
updated: "2026-07-01T08:47:00Z"
---

# OPS-18 Secrets store uses the wrong time zone

Ticket in Platform and deploys (OPS). Status: done. Priority: highest. Assigned to joss. Reported by omar. Created 2026-05-30, updated 2026-07-01.

Only on the largest accounts. The secrets store works for everyone else.

## Links

- ASSIGNED_TO -> [Person:joss](../../people/joss.md) Joss Windlemere
- IN_PROJECT -> [Project:OPS](../README.md) Platform and deploys
- REPORTED_BY -> [Person:omar](../../people/omar.md) Omar Tidewell
- BLOCKS <- [Ticket:OPS-27](OPS-27.md) Deploy pipeline drops jobs during restarts
- DECIDED_IN <- [Decision:D-114](../decisions/D-114.md) For the secrets store, we add an alert before changing anything.
- FIXES <- [Commit:f767ba7fe0](../commits/f767ba7fe0.md) Guard the secrets store (OPS-18)
- RELATES_TO <- [Ticket:LDR-64](../../LDR/tickets/LDR-64.md) (private) Board asks about the secrets store problems in Platform and deploys (plan Quillon)
- RELATES_TO <- [Ticket:OPS-238](OPS-238.md) Deploy pipeline uses the wrong time zone
