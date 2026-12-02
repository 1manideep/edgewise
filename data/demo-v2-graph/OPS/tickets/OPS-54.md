---
_id: "Ticket:OPS-54"
_label: "Ticket"
body: "The fix looks small, but the rate limiter has no tests yet."
created: "2026-07-10T22:09:00Z"
key: "OPS-54"
priority: "medium"
status: "done"
title: "Rate limiter keeps old secrets"
updated: "2026-08-05T19:10:00Z"
---

# OPS-54 Rate limiter keeps old secrets

Ticket in Platform and deploys (OPS). Status: done. Priority: medium. Assigned to deploy-bot. Reported by deploy-bot. Created 2026-07-10, updated 2026-08-05.

The fix looks small, but the rate limiter has no tests yet.

## Links

- ASSIGNED_TO -> [Person:deploy-bot](../../people/deploy-bot.md) Deploy Bot
- BLOCKS -> [Ticket:OPS-79](OPS-79.md) Status page breaks on empty results
- IN_PROJECT -> [Project:OPS](../README.md) Platform and deploys
- REFERENCES -> [Doc:docs/platform/rate-limiter-faq.md](../docs/rate-limiter-faq.md) Rate limiter questions
- RELATES_TO -> [Ticket:OPS-135](OPS-135.md) Database backup uses the wrong time zone
- RELATES_TO -> [Ticket:OPS-80](OPS-80.md) Database backup fails without a clear error
- REPORTED_BY -> [Person:deploy-bot](../../people/deploy-bot.md) Deploy Bot
- FIXES <- [Commit:04dd56cbae](../commits/04dd56cbae.md) Log rate limiter handling (OPS-54)
- RELATES_TO <- [Ticket:OPS-95](OPS-95.md) Certificate renewal skips the health check
