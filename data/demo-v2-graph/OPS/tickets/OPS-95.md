---
_id: "Ticket:OPS-95"
_label: "Ticket"
body: "Only on the largest accounts. The certificate renewal works for everyone else."
created: "2026-04-26T14:11:00Z"
key: "OPS-95"
priority: "high"
status: "in review"
title: "Certificate renewal skips the health check"
updated: "2026-05-31T19:59:00Z"
---

# OPS-95 Certificate renewal skips the health check

Ticket in Platform and deploys (OPS). Status: in review. Priority: high. Assigned to release-bot. Reported by lena. Created 2026-04-26, updated 2026-05-31.

Only on the largest accounts. The certificate renewal works for everyone else.

## Links

- ASSIGNED_TO -> [Person:release-bot](../../people/release-bot.md) Release Bot
- BLOCKS -> [Ticket:OPS-28](OPS-28.md) Certificate renewal loses logs during a deploy
- BLOCKS -> [Ticket:OPS-46](OPS-46.md) Alert rule times out at the end of the month
- IN_PROJECT -> [Project:OPS](../README.md) Platform and deploys
- REFERENCES -> [Doc:docs/platform/certificate-renewal-runbook.md](../docs/certificate-renewal-runbook.md) Certificate renewal runbook
- RELATES_TO -> [Ticket:OPS-54](OPS-54.md) Rate limiter keeps old secrets
- REPORTED_BY -> [Person:lena](../../people/lena.md) Lena Brindlecombe
- BLOCKS <- [Ticket:OPS-100](OPS-100.md) Canary deploy rolls back too late
- DECIDED_IN <- [Decision:D-374](../decisions/D-374.md) For the certificate renewal, we rewrite it as a background job.
- DECIDED_IN <- [Decision:D-407](../decisions/D-407.md) For the certificate renewal, we keep the current behavior and document it.
- FIXES <- [Commit:8d58512be9](../commits/8d58512be9.md) Guard certificate renewal handling (OPS-95)
- FIXES <- [Commit:cd48f2552c](../commits/cd48f2552c.md) OPS-95, OPS-44: refactor the certificate renewal
