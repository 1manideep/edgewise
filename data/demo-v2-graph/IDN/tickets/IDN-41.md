---
_id: "Ticket:IDN-41"
_label: "Ticket"
body: "Found while testing something else. Not urgent, but easy to reproduce."
created: "2026-04-03T18:47:00Z"
key: "IDN-41"
priority: "medium"
status: "done"
title: "Password reset accepts an expired code"
updated: "2026-04-30T17:56:00Z"
---

# IDN-41 Password reset accepts an expired code

Ticket in Accounts and sign-in (IDN). Status: done. Priority: medium. Assigned to triage-bot. Reported by delia. Created 2026-04-03, updated 2026-04-30.

Found while testing something else. Not urgent, but easy to reproduce.

## Links

- ASSIGNED_TO -> [Person:triage-bot](../../people/triage-bot.md) Triage Bot
- IN_PROJECT -> [Project:IDN](../README.md) Accounts and sign-in
- REFERENCES -> [Doc:docs/accounts/password-reset-runbook.md](../docs/password-reset-runbook.md) Password reset runbook
- REPORTED_BY -> [Person:delia](../../people/delia.md) Delia Rookhaven
- BLOCKS <- [Ticket:IDN-113](IDN-113.md) Sign in screen signs the user out
- DECIDED_IN <- [Decision:D-146](../decisions/D-146.md) For the password reset, we keep the current behavior and document it.
- FIXES <- [Commit:ca77e1b29d](../commits/ca77e1b29d.md) Refactor password reset handling (IDN-41, IDN-64)
- RELATES_TO <- [Ticket:IDN-68](IDN-68.md) Single sign-on accepts an expired code
