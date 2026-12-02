---
_id: "Ticket:LNT-4"
_label: "Ticket"
body: "Users who reset their password see 'session expired' on their first sign in. The app still holds the old refresh token and tries it before asking for the new password."
created: "2026-09-03T08:00:00Z"
key: "LNT-4"
priority: "highest"
status: "in review"
title: "Sign in fails after a password reset"
updated: "2026-11-22T12:15:00Z"
---

# LNT-4 Sign in fails after a password reset

Ticket in Mobile app (LNT). Status: in review. Priority: highest. Assigned to sefa. Reported by triage-bot. Created 2026-09-03, updated 2026-11-22.

Users who reset their password see 'session expired' on their first sign in. The app still holds the old refresh token and tries it before asking for the new password.

## Links

- ASSIGNED_TO -> [Person:sefa](../../people/sefa.md) Sefa Quillfeather
- IN_PROJECT -> [Project:LNT](../README.md) Mobile app
- RELATES_TO -> [Ticket:LNT-6](LNT-6.md) Clear cached tokens when the password changes
- REPORTED_BY -> [Person:triage-bot](../../people/triage-bot.md) Triage Bot
- FIXES <- [Commit:cf5e1b2cfe](../commits/cf5e1b2cfe.md) Clear the token cache on the first launch after a reset (LNT-4)
