---
_id: "Ticket:LNT-11"
_label: "Ticket"
body: "When two devices change the same item, the last device to sync replaces everything, even fields the other device changed later."
created: "2026-10-01T09:30:00Z"
key: "LNT-11"
priority: "high"
status: "in progress"
title: "Sync conflicts overwrite newer changes"
updated: "2026-11-20T14:00:00Z"
---

# LNT-11 Sync conflicts overwrite newer changes

Ticket in Mobile app (LNT). Status: in progress. Priority: high. Assigned to sefa. Reported by juno. Created 2026-10-01, updated 2026-11-20.

When two devices change the same item, the last device to sync replaces everything, even fields the other device changed later.

## Links

- ASSIGNED_TO -> [Person:sefa](../../people/sefa.md) Sefa Quillfeather
- IN_PROJECT -> [Project:LNT](../README.md) Mobile app
- REFERENCES -> [Doc:docs/mobile/offline-sync.md](../docs/offline-sync.md) Offline sync
- REPORTED_BY -> [Person:juno](../../people/juno.md) Juno Marrowdale
- DECIDED_IN <- [Decision:D-18](../decisions/D-18.md) When offline edits conflict, the newest change wins field by field, and the app keeps the other...
- RELATES_TO <- [Ticket:LNT-9](LNT-9.md) Offline mode loses edits made without a connection
