---
_id: "Ticket:OPS-31"
_label: "Ticket"
body: "Came up in the weekly review. Nobody owns the canary deploy right now."
created: "2026-10-24T08:27:00Z"
key: "OPS-31"
priority: "low"
status: "in progress"
title: "Canary deploy fails on a slow network"
updated: "2026-11-12T16:30:00Z"
---

# OPS-31 Canary deploy fails on a slow network

Ticket in Platform and deploys (OPS). Status: in progress. Priority: low. Assigned to deploy-bot. Reported by kit. Created 2026-10-24, updated 2026-11-12.

Came up in the weekly review. Nobody owns the canary deploy right now.

## Links

- ASSIGNED_TO -> [Person:deploy-bot](../../people/deploy-bot.md) Deploy Bot
- BLOCKS -> [Ticket:OPS-197](OPS-197.md) Worker pool breaks on empty results
- BLOCKS -> [Ticket:OPS-229](OPS-229.md) Build cache loses logs during a deploy
- IN_PROJECT -> [Project:OPS](../README.md) Platform and deploys
- REFERENCES -> [Doc:docs/platform/canary-deploy-overview.md](../docs/canary-deploy-overview.md) How the canary deploy works
- REPORTED_BY -> [Person:kit](../../people/kit.md) Kit Lowmoor
- FIXES <- [Commit:283de41ea4](../commits/283de41ea4.md) OPS-15, OPS-31: guard the canary deploy
