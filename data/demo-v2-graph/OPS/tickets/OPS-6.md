---
_id: "Ticket:OPS-6"
_label: "Ticket"
body: "Seen by 13 customers this week. It started after the last release."
created: "2026-04-06T19:08:00Z"
key: "OPS-6"
priority: "high"
status: "done"
title: "Secrets store shows stale data"
updated: "2026-05-02T13:08:00Z"
---

# OPS-6 Secrets store shows stale data

Ticket in Platform and deploys (OPS). Status: done. Priority: high. Assigned to release-bot. Reported by freya. Created 2026-04-06, updated 2026-05-02.

Seen by 13 customers this week. It started after the last release.

## Links

- ASSIGNED_TO -> [Person:release-bot](../../people/release-bot.md) Release Bot
- BLOCKS -> [Ticket:OPS-108](OPS-108.md) Build cache skips the health check
- BLOCKS -> [Ticket:OPS-135](OPS-135.md) Database backup uses the wrong time zone
- IN_PROJECT -> [Project:OPS](../README.md) Platform and deploys
- REFERENCES -> [Doc:docs/platform/secrets-store-runbook.md](../docs/secrets-store-runbook.md) Secrets store runbook
- REPORTED_BY -> [Person:freya](../../people/freya.md) Freya Mossbanks
- DECIDED_IN <- [Decision:D-491](../decisions/D-491.md) For the secrets store, we roll it out to ten percent of accounts first.
- FIXES <- [Commit:dbb263fa78](../commits/dbb263fa78.md) Add a test for the secrets store (OPS-47, OPS-6)
- FIXES <- [Commit:e450b7ad06](../commits/e450b7ad06.md) Retry secrets store handling (OPS-6, OPS-128)
