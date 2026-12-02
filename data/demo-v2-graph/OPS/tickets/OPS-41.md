---
_id: "Ticket:OPS-41"
_label: "Ticket"
body: "Seen by 38 customers this week. It started after the last release."
created: "2026-04-29T23:12:00Z"
key: "OPS-41"
priority: "low"
status: "done"
title: "Worker pool runs out of disk"
updated: "2026-05-20T06:42:00Z"
---

# OPS-41 Worker pool runs out of disk

Ticket in Platform and deploys (OPS). Status: done. Priority: low. Assigned to ezra. Reported by deploy-bot. Created 2026-04-29, updated 2026-05-20.

Seen by 38 customers this week. It started after the last release.

## Links

- ASSIGNED_TO -> [Person:ezra](../../people/ezra.md) Ezra Fenbrook
- BLOCKS -> [Ticket:LDR-96](../../LDR/tickets/LDR-96.md) (private) Plan Vessaro launch waits on the worker pool in Platform and deploys
- IN_PROJECT -> [Project:OPS](../README.md) Platform and deploys
- REFERENCES -> [Doc:docs/platform/worker-pool-debugging.md](../docs/worker-pool-debugging.md) Debugging the worker pool
- REPORTED_BY -> [Person:deploy-bot](../../people/deploy-bot.md) Deploy Bot
- DECIDED_IN <- [Decision:D-124](../decisions/D-124.md) For the worker pool, we put the change behind a feature flag first.
- DECIDED_IN <- [Decision:D-470](../decisions/D-470.md) For the worker pool, we write a failing test before changing anything.
- FIXES <- [Commit:4948bdc63f](../commits/4948bdc63f.md) Simplify worker pool handling (OPS-41)
- RELATES_TO <- [Ticket:OPS-71](OPS-71.md) Job queue fails without a clear error
