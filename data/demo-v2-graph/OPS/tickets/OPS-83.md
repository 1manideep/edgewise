---
_id: "Ticket:OPS-83"
_label: "Ticket"
body: "About 12 percent of requests to the rate limiter are affected since last week."
created: "2026-06-09T21:59:00Z"
key: "OPS-83"
priority: "high"
status: "done"
title: "Rate limiter fails on a slow network"
updated: "2026-07-09T02:44:00Z"
---

# OPS-83 Rate limiter fails on a slow network

Ticket in Platform and deploys (OPS). Status: done. Priority: high. Assigned to omar. Reported by joss. Created 2026-06-09, updated 2026-07-09.

About 12 percent of requests to the rate limiter are affected since last week.

## Links

- ASSIGNED_TO -> [Person:omar](../../people/omar.md) Omar Tidewell
- BLOCKS -> [Ticket:OPS-60](OPS-60.md) Build cache alerts too often
- IN_PROJECT -> [Project:OPS](../README.md) Platform and deploys
- REFERENCES -> [Doc:docs/platform/secrets-store-debugging.md](../docs/secrets-store-debugging.md) Debugging the secrets store
- REPORTED_BY -> [Person:joss](../../people/joss.md) Joss Windlemere
- BLOCKS <- [Ticket:OPS-121](OPS-121.md) Canary deploy keeps old secrets
- BLOCKS <- [Ticket:OPS-175](OPS-175.md) Log shipping loses logs during a deploy
- FIXES <- [Commit:e979d675bc](../commits/e979d675bc.md) Add a test for the rate limiter (OPS-59, OPS-83)
- FIXES <- [Commit:f9e99711aa](../commits/f9e99711aa.md) Handle rate limiter handling (OPS-83)
- FIXES <- [Commit:fe74ba6a66](../commits/fe74ba6a66.md) OPS-83, OPS-5: handle the rate limiter
