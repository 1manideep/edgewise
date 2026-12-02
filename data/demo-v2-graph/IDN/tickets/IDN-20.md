---
_id: "Ticket:IDN-20"
_label: "Ticket"
body: "A customer sent a screenshot. The account deletion looks fine in staging."
created: "2026-04-22T21:41:00Z"
key: "IDN-20"
priority: "highest"
status: "done"
title: "Account deletion expires too early"
updated: "2026-04-28T19:42:00Z"
---

# IDN-20 Account deletion expires too early

Ticket in Accounts and sign-in (IDN). Status: done. Priority: highest. Assigned to qa-bot. Reported by triage-bot. Created 2026-04-22, updated 2026-04-28.

A customer sent a screenshot. The account deletion looks fine in staging.

## Links

- ASSIGNED_TO -> [Person:qa-bot](../../people/qa-bot.md) QA Bot
- IN_PROJECT -> [Project:IDN](../README.md) Accounts and sign-in
- REFERENCES -> [Doc:docs/accounts/sign-in-screen-overview.md](../docs/sign-in-screen-overview.md) How the sign in screen works
- RELATES_TO -> [Ticket:IDN-167](IDN-167.md) Profile page shows the wrong account
- REPORTED_BY -> [Person:triage-bot](../../people/triage-bot.md) Triage Bot
- BLOCKS <- [Ticket:IDN-189](IDN-189.md) Recovery code expires too early
- FIXES <- [Commit:69a30393da](../commits/69a30393da.md) IDN-20: log the account deletion
- FIXES <- [Commit:f21938b144](../commits/f21938b144.md) Speed up the account deletion (IDN-20, IDN-212)
- RELATES_TO <- [Ticket:IDN-35](IDN-35.md) Password reset locks out the wrong user
