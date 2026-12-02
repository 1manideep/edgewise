---
_id: "Ticket:OPS-37"
_label: "Ticket"
body: "Happens only for some accounts. Logs show nothing unusual around the worker pool."
created: "2026-11-15T04:44:00Z"
key: "OPS-37"
priority: "lowest"
status: "in review"
title: "Worker pool is slow for large accounts"
updated: "2026-11-23T07:18:00Z"
---

# OPS-37 Worker pool is slow for large accounts

Ticket in Platform and deploys (OPS). Status: in review. Priority: lowest. Assigned to kit. Reported by hugo. Created 2026-11-15, updated 2026-11-23.

Happens only for some accounts. Logs show nothing unusual around the worker pool.

## Links

- ASSIGNED_TO -> [Person:kit](../../people/kit.md) Kit Lowmoor
- IN_PROJECT -> [Project:OPS](../README.md) Platform and deploys
- REFERENCES -> [Doc:docs/platform/worker-pool-overview.md](../docs/worker-pool-overview.md) How the worker pool works
- RELATES_TO -> [Ticket:OPS-197](OPS-197.md) Worker pool breaks on empty results
- REPORTED_BY -> [Person:hugo](../../people/hugo.md) Hugo Pennering
- BLOCKS <- [Ticket:OPS-207](OPS-207.md) Load balancer pages the wrong team
- BLOCKS <- [Ticket:OPS-58](OPS-58.md) Disk cleanup job shows stale data
- DECIDED_IN <- [Decision:D-172](../decisions/D-172.md) For the worker pool, we roll it out to ten percent of accounts first.
- DECIDED_IN <- [Decision:D-526](../decisions/D-526.md) For the worker pool, we keep the current behavior and document it.
- FIXES <- [Commit:4922551ece](../commits/4922551ece.md) Retry the worker pool (OPS-37, OPS-144)
- FIXES <- [Commit:e23480a11b](../commits/e23480a11b.md) Log worker pool handling (OPS-37, OPS-200)
- RELATES_TO <- [Ticket:OPS-129](OPS-129.md) Worker pool shows stale data
- RELATES_TO <- [Ticket:OPS-203](OPS-203.md) Job queue skips the health check
