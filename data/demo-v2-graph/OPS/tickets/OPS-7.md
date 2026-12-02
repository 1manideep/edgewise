---
_id: "Ticket:OPS-7"
_label: "Ticket"
body: "Happens only for some accounts. Logs show nothing unusual around the secrets store."
created: "2026-06-25T07:36:00Z"
key: "OPS-7"
priority: "medium"
status: "open"
title: "Secrets store drops jobs during restarts"
updated: "2026-07-06T18:36:00Z"
---

# OPS-7 Secrets store drops jobs during restarts

Ticket in Platform and deploys (OPS). Status: open. Priority: medium. Assigned to joss. Reported by kit. Created 2026-06-25, updated 2026-07-06.

Happens only for some accounts. Logs show nothing unusual around the secrets store.

## Links

- ASSIGNED_TO -> [Person:joss](../../people/joss.md) Joss Windlemere
- IN_PROJECT -> [Project:OPS](../README.md) Platform and deploys
- REFERENCES -> [Doc:docs/platform/secrets-store-faq.md](../docs/secrets-store-faq.md) Secrets store questions
- REPORTED_BY -> [Person:kit](../../people/kit.md) Kit Lowmoor
- BLOCKS <- [Ticket:OPS-106](OPS-106.md) Disk cleanup job breaks on empty results
- FIXES <- [Commit:b74fa31623](../commits/b74fa31623.md) Log the secrets store (OPS-225, OPS-7)
