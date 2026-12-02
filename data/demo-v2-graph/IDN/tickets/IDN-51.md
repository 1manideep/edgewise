---
_id: "Ticket:IDN-51"
_label: "Ticket"
body: "The fix looks small, but the account deletion has no tests yet."
created: "2026-05-30T20:22:00Z"
key: "IDN-51"
priority: "highest"
status: "in progress"
title: "Account deletion locks out the wrong user"
updated: "2026-07-29T04:53:00Z"
---

# IDN-51 Account deletion locks out the wrong user

Ticket in Accounts and sign-in (IDN). Status: in progress. Priority: highest. Assigned to qa-bot. Reported by sefa. Created 2026-05-30, updated 2026-07-29.

The fix looks small, but the account deletion has no tests yet.

## Links

- ASSIGNED_TO -> [Person:qa-bot](../../people/qa-bot.md) QA Bot
- IN_PROJECT -> [Project:IDN](../README.md) Accounts and sign-in
- REPORTED_BY -> [Person:sefa](../../people/sefa.md) Sefa Quillfeather
- BLOCKS <- [Ticket:IDN-142](IDN-142.md) Lockout timer loops back to the start
- BLOCKS <- [Ticket:IDN-220](IDN-220.md) Session token repeats after a reset
- DECIDED_IN <- [Decision:D-162](../decisions/D-162.md) For the account deletion, we roll it out to ten percent of accounts first.
- FIXES <- [Commit:1455027934](../commits/1455027934.md) IDN-51, IDN-211: clean up the account deletion
- FIXES <- [Commit:71bcab4d46](../commits/71bcab4d46.md) IDN-51: simplify the account deletion
- RELATES_TO <- [Ticket:IDN-187](IDN-187.md) Account deletion is slow for large accounts
