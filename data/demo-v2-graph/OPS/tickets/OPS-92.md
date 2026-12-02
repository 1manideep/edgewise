---
_id: "Ticket:OPS-92"
_label: "Ticket"
body: "Two customers asked about this on the same day. Both use the log shipping every day."
created: "2026-03-17T05:36:00Z"
key: "OPS-92"
priority: "medium"
status: "cancelled"
title: "Log shipping is slow for large accounts"
updated: "2026-05-14T15:07:00Z"
---

# OPS-92 Log shipping is slow for large accounts

Ticket in Platform and deploys (OPS). Status: cancelled. Priority: medium. Assigned to ezra. Reported by release-bot. Created 2026-03-17, updated 2026-05-14.

Two customers asked about this on the same day. Both use the log shipping every day.

## Links

- ASSIGNED_TO -> [Person:ezra](../../people/ezra.md) Ezra Fenbrook
- IN_PROJECT -> [Project:OPS](../README.md) Platform and deploys
- RELATES_TO -> [Ticket:OPS-178](OPS-178.md) Certificate renewal keeps old secrets
- REPORTED_BY -> [Person:release-bot](../../people/release-bot.md) Release Bot
- BLOCKS <- [Ticket:OPS-190](OPS-190.md) Canary deploy skips the health check
- FIXES <- [Commit:427e712e0a](../commits/427e712e0a.md) Add a test for the log shipping (OPS-21, OPS-92)
- FIXES <- [Commit:48e815bf30](../commits/48e815bf30.md) Simplify the log shipping (OPS-21, OPS-92)
- RELATES_TO <- [Ticket:OPS-75](OPS-75.md) Certificate renewal starts before the database is ready
