---
_id: "Ticket:OPS-35"
_label: "Ticket"
body: "A customer sent a screenshot. The certificate renewal looks fine in staging."
created: "2026-11-08T11:02:00Z"
key: "OPS-35"
priority: "medium"
status: "done"
title: "Certificate renewal is slow for large accounts"
updated: "2026-11-19T15:00:00Z"
---

# OPS-35 Certificate renewal is slow for large accounts

Ticket in Platform and deploys (OPS). Status: done. Priority: medium. Assigned to release-bot. Reported by mila. Created 2026-11-08, updated 2026-11-19.

A customer sent a screenshot. The certificate renewal looks fine in staging.

## Links

- ASSIGNED_TO -> [Person:release-bot](../../people/release-bot.md) Release Bot
- IN_PROJECT -> [Project:OPS](../README.md) Platform and deploys
- REFERENCES -> [Doc:docs/platform/certificate-renewal-overview.md](../docs/certificate-renewal-overview.md) How the certificate renewal works
- REPORTED_BY -> [Person:mila](../../people/mila.md) Mila Grayhaven
- BLOCKS <- [Ticket:OPS-78](OPS-78.md) Log shipping shows stale data
- DECIDED_IN <- [Decision:D-542](../decisions/D-542.md) For the certificate renewal, we add an alert before changing anything.
- FIXES <- [Commit:2afd0d56fe](../commits/2afd0d56fe.md) OPS-35: handle the certificate renewal
- FIXES <- [Commit:3959b23698](../commits/3959b23698.md) OPS-35, OPS-217: clean up the certificate renewal
- FIXES <- [Commit:f7bd5f0184](../commits/f7bd5f0184.md) OPS-35, OPS-158: fix the certificate renewal
- FIXES <- [Commit:f9b6f384b3](../commits/f9b6f384b3.md) OPS-35: fix the certificate renewal
