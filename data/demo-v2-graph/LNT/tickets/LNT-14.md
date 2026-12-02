---
_id: "Ticket:LNT-14"
_label: "Ticket"
body: "Android phones signed in to two accounts get every push notification twice."
created: "2026-10-05T16:00:00Z"
key: "LNT-14"
priority: "medium"
status: "done"
title: "Push notifications arrive twice on Android"
updated: "2026-11-12T10:00:00Z"
---

# LNT-14 Push notifications arrive twice on Android

Ticket in Mobile app (LNT). Status: done. Priority: medium. Assigned to tomas. Reported by triage-bot. Created 2026-10-05, updated 2026-11-12.

Android phones signed in to two accounts get every push notification twice.

## Links

- ASSIGNED_TO -> [Person:tomas](../../people/tomas.md) Tomas Ashgrove-Lee
- IN_PROJECT -> [Project:LNT](../README.md) Mobile app
- REPORTED_BY -> [Person:triage-bot](../../people/triage-bot.md) Triage Bot
- DECIDED_IN <- [Decision:D-19](../decisions/D-19.md) Android uses one notification channel per account, and the server sends each push once with a...
- DUPLICATES <- [Ticket:LNT-16](LNT-16.md) Duplicate push notifications
- FIXES <- [Commit:8dbddc4ba4](../commits/8dbddc4ba4.md) One notification channel per account on Android (LNT-14)
