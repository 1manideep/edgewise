---
_id: "Ticket:LNT-23"
_label: "Ticket"
body: "Low impact, but it confuses people every time it happens."
created: "2026-08-02T15:26:00Z"
key: "LNT-23"
priority: "high"
status: "in review"
title: "Offline cache times out at the end of the month"
updated: "2026-08-13T01:45:00Z"
---

# LNT-23 Offline cache times out at the end of the month

Ticket in Mobile app (LNT). Status: in review. Priority: high. Assigned to ines. Reported by theo. Created 2026-08-02, updated 2026-08-13.

Low impact, but it confuses people every time it happens.

## Links

- ASSIGNED_TO -> [Person:ines](../../people/ines.md) Ines Fallowmere
- IN_PROJECT -> [Project:LNT](../README.md) Mobile app
- REFERENCES -> [Doc:docs/mobile/offline-cache-debugging.md](../docs/offline-cache-debugging.md) Debugging the offline cache
- REPORTED_BY -> [Person:theo](../../people/theo.md) Theo Larkwhistle
- DECIDED_IN <- [Decision:D-450](../decisions/D-450.md) For the offline cache, we fix it in the next release.
- DECIDED_IN <- [Decision:D-462](../decisions/D-462.md) For the offline cache, we rewrite it as a background job.
- FIXES <- [Commit:7fde20da56](../commits/7fde20da56.md) LNT-23: retry the offline cache
- FIXES <- [Commit:c337de6392](../commits/c337de6392.md) LNT-23: speed up the offline cache
- RELATES_TO <- [Ticket:LNT-233](LNT-233.md) Push notification times out at the end of the month
- RELATES_TO <- [Ticket:LNT-87](LNT-87.md) Deep link opens the wrong screen
