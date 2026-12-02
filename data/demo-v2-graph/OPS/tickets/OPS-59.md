---
_id: "Ticket:OPS-59"
_label: "Ticket"
body: "Came up in the weekly review. Nobody owns the rate limiter right now."
created: "2026-03-07T05:37:00Z"
key: "OPS-59"
priority: "medium"
status: "in review"
title: "Rate limiter alerts too often"
updated: "2026-04-13T11:53:00Z"
---

# OPS-59 Rate limiter alerts too often

Ticket in Platform and deploys (OPS). Status: in review. Priority: medium. Assigned to deploy-bot. Reported by qa-bot. Created 2026-03-07, updated 2026-04-13.

Came up in the weekly review. Nobody owns the rate limiter right now.

## Links

- ASSIGNED_TO -> [Person:deploy-bot](../../people/deploy-bot.md) Deploy Bot
- IN_PROJECT -> [Project:OPS](../README.md) Platform and deploys
- REFERENCES -> [Doc:docs/help/reply-macro-faq.md](../../HLP/docs/reply-macro-faq.md) Reply macro questions
- REFERENCES -> [Doc:docs/platform/build-cache-overview.md](../docs/build-cache-overview.md) How the build cache works
- RELATES_TO -> [Ticket:OPS-29](OPS-29.md) Log shipping retries forever
- REPORTED_BY -> [Person:qa-bot](../../people/qa-bot.md) QA Bot
- DUPLICATES <- [Ticket:OPS-204](OPS-204.md) Rate limiter uses the wrong time zone
- FIXES <- [Commit:506a7b89c3](../commits/506a7b89c3.md) OPS-59: retry the rate limiter
- FIXES <- [Commit:c45c17ffe8](../commits/c45c17ffe8.md) Clean up the rate limiter (OPS-59)
- FIXES <- [Commit:e979d675bc](../commits/e979d675bc.md) Add a test for the rate limiter (OPS-59, OPS-83)
- RELATES_TO <- [Ticket:OPS-194](OPS-194.md) Canary deploy misses one region
- RELATES_TO <- [Ticket:OPS-197](OPS-197.md) Worker pool breaks on empty results
- RELATES_TO <- [Ticket:OPS-214](OPS-214.md) Build cache runs out of disk
- RELATES_TO <- [Ticket:OPS-98](OPS-98.md) Certificate renewal alerts too often
