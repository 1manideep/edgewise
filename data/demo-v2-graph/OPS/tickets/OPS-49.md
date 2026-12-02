---
_id: "Ticket:OPS-49"
_label: "Ticket"
body: "Seen by 20 customers this week. It started after the last release."
created: "2026-04-17T20:52:00Z"
key: "OPS-49"
priority: "medium"
status: "in review"
title: "Secrets store starts before the database is ready"
updated: "2026-05-25T23:44:00Z"
---

# OPS-49 Secrets store starts before the database is ready

Ticket in Platform and deploys (OPS). Status: in review. Priority: medium. Assigned to mila. Reported by release-bot. Created 2026-04-17, updated 2026-05-25.

Seen by 20 customers this week. It started after the last release.

## Links

- ASSIGNED_TO -> [Person:mila](../../people/mila.md) Mila Grayhaven
- IN_PROJECT -> [Project:OPS](../README.md) Platform and deploys
- RELATES_TO -> [Ticket:OPS-43](OPS-43.md) Database backup runs out of disk
- REPORTED_BY -> [Person:release-bot](../../people/release-bot.md) Release Bot
- DECIDED_IN <- [Decision:D-444](../decisions/D-444.md) For the secrets store, we roll it out to ten percent of accounts first.
- FIXES <- [Commit:7796c07429](../commits/7796c07429.md) Add a test for the secrets store (OPS-225, OPS-49)
- FIXES <- [Commit:92bcc77c6b](../commits/92bcc77c6b.md) Speed up the secrets store (OPS-49)
- FIXES <- [Commit:f2d189932a](../commits/f2d189932a.md) Handle the secrets store (OPS-49)
- RELATES_TO <- [Ticket:OPS-177](OPS-177.md) Build cache drops jobs during restarts
