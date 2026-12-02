---
_id: "Ticket:OPS-47"
_label: "Ticket"
body: "About 21 percent of requests to the secrets store are affected since last week."
created: "2026-03-18T18:15:00Z"
key: "OPS-47"
priority: "high"
status: "in progress"
title: "Secrets store skips the health check"
updated: "2026-04-11T19:14:00Z"
---

# OPS-47 Secrets store skips the health check

Ticket in Platform and deploys (OPS). Status: in progress. Priority: high. Assigned to omar. Reported by deploy-bot. Created 2026-03-18, updated 2026-04-11.

About 21 percent of requests to the secrets store are affected since last week.

## Links

- ASSIGNED_TO -> [Person:omar](../../people/omar.md) Omar Tidewell
- IN_PROJECT -> [Project:OPS](../README.md) Platform and deploys
- REFERENCES -> [Doc:docs/platform/build-cache-limits.md](../docs/build-cache-limits.md) Build cache limits
- REPORTED_BY -> [Person:deploy-bot](../../people/deploy-bot.md) Deploy Bot
- BLOCKS <- [Ticket:OPS-206](OPS-206.md) Deploy pipeline skips the health check
- DECIDED_IN <- [Decision:D-111](../decisions/D-111.md) For the secrets store, we rewrite it as a background job.
- FIXES <- [Commit:dbb263fa78](../commits/dbb263fa78.md) Add a test for the secrets store (OPS-47, OPS-6)
