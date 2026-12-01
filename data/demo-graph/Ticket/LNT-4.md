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

Users who reset their password see 'session expired' on their first sign in. The app still holds the old refresh token and tries it before asking for the new password.

## Links

- ASSIGNED_TO -> [Person:sefa](../Person/sefa.md)
- IN_PROJECT -> [Project:LNT](../Project/LNT.md)
- RELATES_TO -> [Ticket:LNT-6](../Ticket/LNT-6.md)
- REPORTED_BY -> [Person:triage-bot](../Person/triage-bot.md)
- FIXES <- [Commit:cf5e1b2cfe](../Commit/cf5e1b2cfe.md)
