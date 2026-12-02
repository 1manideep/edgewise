---
_id: "Ticket:OPS-67"
_label: "Ticket"
body: "Reported in support twice. Steps: open the build cache, wait a minute, try again."
created: "2026-07-18T23:01:00Z"
key: "OPS-67"
priority: "medium"
status: "done"
title: "Build cache keeps old secrets"
updated: "2026-08-30T06:13:00Z"
---

# OPS-67 Build cache keeps old secrets

Ticket in Platform and deploys (OPS). Status: done. Priority: medium. Assigned to joss. Reported by ezra. Created 2026-07-18, updated 2026-08-30.

Reported in support twice. Steps: open the build cache, wait a minute, try again.

## Links

- ASSIGNED_TO -> [Person:joss](../../people/joss.md) Joss Windlemere
- BLOCKS -> [Ticket:OPS-110](OPS-110.md) Job queue misses one region
- BLOCKS -> [Ticket:OPS-87](OPS-87.md) Load balancer alerts too often
- IN_PROJECT -> [Project:OPS](../README.md) Platform and deploys
- REFERENCES -> [Doc:docs/platform/build-cache-faq.md](../docs/build-cache-faq.md) Build cache questions
- RELATES_TO -> [Ticket:OPS-113](OPS-113.md) Disk cleanup job times out at the end of the month
- RELATES_TO -> [Ticket:OPS-220](OPS-220.md) Deploy pipeline pages the wrong team
- REPORTED_BY -> [Person:ezra](../../people/ezra.md) Ezra Fenbrook
- DECIDED_IN <- [Decision:D-268](../decisions/D-268.md) For the build cache, we ship a small fix now and a full fix next month.
- FIXES <- [Commit:f9f5b19601](../commits/f9f5b19601.md) Add a test for the build cache (OPS-67)
