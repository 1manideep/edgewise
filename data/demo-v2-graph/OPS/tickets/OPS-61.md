---
_id: "Ticket:OPS-61"
_label: "Ticket"
body: "Only on the largest accounts. The job queue works for everyone else."
created: "2026-03-05T20:49:00Z"
key: "OPS-61"
priority: "lowest"
status: "done"
title: "Job queue fails on a slow network"
updated: "2026-03-26T02:46:00Z"
---

# OPS-61 Job queue fails on a slow network

Ticket in Platform and deploys (OPS). Status: done. Priority: lowest. Assigned to ezra. Reported by hugo. Created 2026-03-05, updated 2026-03-26.

Only on the largest accounts. The job queue works for everyone else.

## Links

- ASSIGNED_TO -> [Person:ezra](../../people/ezra.md) Ezra Fenbrook
- BLOCKS -> [Ticket:OPS-110](OPS-110.md) Job queue misses one region
- IN_PROJECT -> [Project:OPS](../README.md) Platform and deploys
- RELATES_TO -> [Ticket:OPS-38](OPS-38.md) Job queue keeps old secrets
- REPORTED_BY -> [Person:hugo](../../people/hugo.md) Hugo Pennering
- DECIDED_IN <- [Decision:D-153](../decisions/D-153.md) For the job queue, we ask support to collect two more examples first.
- FIXES <- [Commit:6f21d08046](../commits/6f21d08046.md) OPS-61: speed up the job queue
- FIXES <- [Commit:b4bb371a41](../commits/b4bb371a41.md) Fix the job queue (OPS-61)
- FIXES <- [Commit:c15746b957](../commits/c15746b957.md) Log the job queue (OPS-16, OPS-61)
